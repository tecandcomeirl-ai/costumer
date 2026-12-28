#!/usr/bin/env bash
# Diagnostica por qué Docker no puede descargar la imagen base (error «network is unreachable» al construir) y si la
# imagen ya está en tu equipo. Uso:  bash scripts/diagnose_docker.sh        (o:  make diagnose)
IMAGE=${IMAGE:-odoo:19.0}
ok()   { printf "  [OK]    %s\n" "$*"; }
bad()  { printf "  [FALLA] %s\n" "$*"; PROBLEMS=$((PROBLEMS+1)); }
info() { printf "  [i]     %s\n" "$*"; }
PROBLEMS=0
echo "1) Docker"
if ! command -v docker >/dev/null 2>&1; then bad "no se encontró el comando docker"; exit 1; fi
docker info >/dev/null 2>&1 && ok "el servicio Docker responde" || bad "Docker no responde (¿está iniciado Docker Desktop / el servicio?)"
echo "2) Imagen base $IMAGE"
if docker image inspect "$IMAGE" >/dev/null 2>&1; then ok "ya existe en tu equipo (se puede construir sin descargarla)"; HAVE_IMAGE=1
else info "no está descargada: la primera construcción necesita internet"; HAVE_IMAGE=0; fi
echo "3) Conectividad hacia Docker Hub"
if command -v getent >/dev/null 2>&1; then
  getent hosts registry-1.docker.io >/dev/null 2>&1 && ok "DNS resuelve registry-1.docker.io" || bad "el DNS no resuelve registry-1.docker.io"
fi
if command -v curl >/dev/null 2>&1; then
  code=$(curl -4 -sS -m 10 -o /dev/null -w "%{http_code}" https://registry-1.docker.io/v2/ 2>/tmp/diag_curl.err)
  if [ "$code" = "401" ] || [ "$code" = "200" ]; then ok "Docker Hub responde por IPv4 (HTTP $code es lo esperado)"
  else bad "no hay conexión por IPv4 con Docker Hub: $(tr '\n' ' ' </tmp/diag_curl.err | cut -c1-120)"; fi
  code6=$(curl -6 -sS -m 6 -o /dev/null -w "%{http_code}" https://registry-1.docker.io/v2/ 2>/dev/null)
  [ "$code6" = "401" ] && info "IPv6 también funciona" || info "IPv6 no disponible (no es un problema por sí solo)"
else info "curl no está instalado: no se probó la conexión"; fi
echo "4) Proxy / VPN"
env | grep -iE "^(http|https|no)_proxy=" | sed 's/^/  [i]     /' | cut -c1-110
docker info 2>/dev/null | grep -iE "proxy" | sed 's/^ */  [i]     Docker: /'
[ -z "$(env | grep -iE '^(http|https)_proxy=')" ] && info "sin proxy configurado en el entorno"
echo
if [ "$PROBLEMS" -eq 0 ]; then
  echo "Sin problemas de conectividad detectados. Si el build sigue fallando: make build"
else
  echo "Hay $PROBLEMS problema(s). Qué hacer:"
  echo "  - Comprueba que el equipo tenga internet (abre https://hub.docker.com en el navegador) y desactiva/reinicia la VPN."
  echo "  - En Windows con WSL2 es frecuente perder la red tras suspender el equipo:  wsl --shutdown  y reinicia Docker Desktop."
  echo "  - Si usas proxy: Docker Desktop > Settings > Resources > Proxies (o /etc/systemd/system/docker.service.d/)."
  if [ "$HAVE_IMAGE" = 1 ]; then
    echo "  - Como $IMAGE ya está descargada, puedes construir sin internet:  make build-offline"
    echo "    (las librerías Python van incluidas en vendor/wheels, no se descargan)."
  else
    echo "  - Sin $IMAGE descargada no se puede construir sin internet: conéctate una vez y ejecuta  docker pull $IMAGE"
  fi
fi
exit $PROBLEMS
