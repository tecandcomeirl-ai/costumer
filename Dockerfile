FROM odoo:19.0

USER root

# Dependencias Python de l10n_pe_sunat_beta (firma XMLDSig), instaladas SIN internet desde vendor/wheels (con respaldo a PyPI).
#
# IMPORTANTE: se congelan las librerías que ya trae el sistema (cryptography, pyOpenSSL, lxml, requests). Sin esto, pip instalaba
# signxml 5.x y, con él, una cryptography nueva que rompe el pyOpenSSL del sistema: Odoo no arrancaba
# («module 'lib' has no attribute 'GEN_EMAIL'»). Con las restricciones pip elige el signxml compatible con la cryptography de la
# imagen (3.2.x o 4.x; el tope <5 de requirements.txt evita las 5.x, que no sirven). La última comprobación hace fallar el
# build si algo no se importa.
ENV PIP_BREAK_SYSTEM_PACKAGES=1
COPY addons/l10n_pe_sunat_beta/requirements.txt /tmp/requirements.txt
COPY vendor/wheels /tmp/wheels
RUN python3 -c "import importlib.metadata as m; print('\n'.join('%s==%s' % (n, m.version(n)) for n in ('cryptography', 'pyOpenSSL', 'lxml', 'requests')))" > /tmp/constraints.txt \
 && cat /tmp/constraints.txt \
 && ( pip3 install --no-cache-dir --no-index --find-links /tmp/wheels -c /tmp/constraints.txt -r /tmp/requirements.txt \
      || pip3 install --no-cache-dir -c /tmp/constraints.txt -r /tmp/requirements.txt ) \
 && python3 -c "import OpenSSL, signxml, lxml, cryptography, num2words, certifi; print('Dependencias OK | cryptography', cryptography.__version__, '| pyOpenSSL', OpenSSL.__version__)" \
 && rm -rf /tmp/requirements.txt /tmp/constraints.txt /tmp/wheels

USER odoo
