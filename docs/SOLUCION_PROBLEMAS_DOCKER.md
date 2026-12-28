# Solución de problemas de Docker

## 1. Odoo no arranca: `AttributeError: module 'lib' has no attribute 'GEN_EMAIL'`
**Síntoma:** el contenedor `odoo19_web` se cae al iniciar con `Couldn't load module base` y un error en `OpenSSL/crypto.py`.

**Causa:** el `Dockerfile` anterior ejecutaba `pip install` sin restricciones. `signxml` 5.x exige una `cryptography` nueva y `pip`
la instalaba encima de la del sistema; el `pyOpenSSL` que trae la imagen de Odoo no es compatible con esa versión y Odoo no podía
ni cargar el módulo `base`. (Reproducido: pyOpenSSL 25.0.0 + cryptography 51 da exactamente ese error.)

**Solución (ya incluida en el proyecto):**
- El `Dockerfile` congela `cryptography`, `pyOpenSSL`, `lxml` y `requests` a las versiones que ya trae la imagen, de modo que `pip` no
  puede cambiarlas, y `requirements.txt` limita `signxml` a `>=3.2,<5`. `pip` elige solo la versión compatible con la imagen
  (3.2.x con cryptography 41; 4.x con 43 o más).
- Las librerías (`signxml`, `num2words`, `docopt`, `certifi`) vienen en `vendor/wheels`: no se descargan de internet.
- Al final del build se comprueba que todo se importa; si algo falla, **falla el build, no el arranque**.

**Qué hacer:**
```bash
docker compose down
docker compose build --no-cache          # busca en la salida: «Dependencias OK | cryptography ... | pyOpenSSL ...»
docker compose up -d
make check-image                         # confirma las versiones dentro de la imagen
```
Para saber qué trae tu imagen base (útil si el build aún falla; envíame esta salida):
```bash
docker run --rm --entrypoint python3 odoo:19.0 -c "import importlib.metadata as m; print({n: m.version(n) for n in ('cryptography','pyOpenSSL','lxml','requests')})"
```
Verifica también que el build use el Dockerfile nuevo: la línea `transferring dockerfile` debe mostrar más de 1 kB (el anterior pesaba 340 B).

## 2. `failed to resolve source metadata for docker.io/library/odoo:19.0 ... network is unreachable`
**Causa:** Docker no tiene salida a internet hacia Docker Hub para descargar la imagen base (`FROM odoo:19.0`). No es un defecto del código.

**Diagnóstico:** `make diagnose` (o `bash scripts/diagnose_docker.sh`) revisa Docker, si la imagen ya está descargada, el DNS, la
conexión con Docker Hub por IPv4 e IPv6, y el proxy.

**Causas habituales y qué hacer:**
- Sin internet o VPN que corta la ruta: revisa la conexión y desactiva/reinicia la VPN.
- Windows con WSL2: la red suele quedar rota tras suspender el equipo → `wsl --shutdown` y reiniciar Docker Desktop.
- Detrás de un proxy: configurarlo en Docker Desktop (Settings → Resources → Proxies) o en el servicio de Docker.
- **Si `odoo:19.0` ya está descargada** (compruébalo con `docker image ls odoo`) puedes construir sin internet:
  ```bash
  make build-offline     # usa el constructor clásico, que no consulta el registro; las librerías Python ya van en vendor/wheels
  ```
  (No lo he podido probar en un Docker real; si falla, `make diagnose` indica el siguiente paso.)
- Si la imagen **no** está descargada, hace falta conectarse al menos una vez: `docker pull odoo:19.0`.

## 3. `FATAL: database "odoo" does not exist` en el log de PostgreSQL
Inofensivo: lo causaba la comprobación de salud de la base de datos, que se conectaba a una base llamada como el usuario.
Ya no ocurre (ahora consulta la base `postgres`).

## 4. Primer arranque
Con el contenedor funcionando, crea la base en `http://localhost:8069` e instala los módulos con `make install-all`
(o `make install MODULE=l10n_pe_sunat_beta`). Los datos de prueba: `make seed`.

## 5. Comprobar que todo cargó correctamente
Con el contenedor en marcha y los módulos instalados (`make install-all`):
```bash
make verify DB=odoo19        # o: python3 scripts/verify_server.py http://localhost:8069 odoo19 admin admin
```
Revisa salud, login, que estén instalados los 10 módulos del proyecto, que todos sus modelos y vistas se construyan, que las
acciones y menús funcionen y que el cliente web genere sus paquetes JS/CSS. Cada línea marca `[OK]` o `[FALLA]` con el motivo.
Si el servidor no está en `localhost:8069`, pasa la URL como primer argumento.
