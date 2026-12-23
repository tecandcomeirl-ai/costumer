"""Servidor SUNAT simulado para pruebas de punta a punta (HTTP real en localhost).

Atiende los servicios que usa el proyecto: billService (SOAP: sendBill, sendSummary, getStatus),
billConsultService (SOAP: getStatusCdr), OAuth2 + validación de comprobantes (REST) y GRE (REST).

Aplica reglas parecidas a las de SUNAT para que el flujo completo (XML, firma, ZIP, CDR) se ejerza de verdad:
usuario/clave SOL, nombre del archivo, ZIP con un solo XML, **firma digital válida**, ID del XML = nombre del
archivo, totales coherentes, duplicados, bajas de comprobantes que no existen, etc.

LIMITACIÓN: NO es SUNAT. Los códigos de rechazo ``SIMxx`` son propios del simulador; 0102 (credenciales) y 1033
(duplicado) imitan a SUNAT. No valida contra los XSD oficiales UBL 2.1 ni el catálogo completo de errores. Sirve
para detectar errores de integración propios, no para certificar la aceptación real de SUNAT.
"""
import base64
import hashlib
import io
import json
import re
import threading
import uuid
import zipfile
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs

from lxml import etree
from signxml import XMLVerifier

NS = {
    "cac": "urn:oasis:names:specification:ubl:schema:xsd:CommonAggregateComponents-2",
    "cbc": "urn:oasis:names:specification:ubl:schema:xsd:CommonBasicComponents-2",
    "sac": "urn:sunat:names:specification:ubl:peru:schema:xsd:SunatAggregateComponents-1",
}
WSSE = "http://docs.oasis-open.org/wss/2004/01/oasis-200401-wss-wssecurity-secext-1.0.xsd"
SOAP_ENV = "http://schemas.xmlsoap.org/soap/envelope/"
BILL_FILE = re.compile(r"^(\d{11})-(01|03|07|08)-([A-Z0-9]{4})-(\d{1,8})$")
SUMMARY_FILE = re.compile(r"^(\d{11})-(RC|RA)-(\d{8})-(\d{1,5})$")
GRE_FILE = re.compile(r"^(\d{11})-09-([A-Z0-9]{4})-(\d{1,8})$")
LINES = "*[local-name()='InvoiceLine' or local-name()='CreditNoteLine' or local-name()='DebitNoteLine']"


class Fault(Exception):
    def __init__(self, code, message, status=500):
        super().__init__(message)
        self.code, self.message, self.status = code, message, status


def _local(el):
    return etree.QName(el).localname


def _money(root, xpath):
    found = root.xpath(xpath, namespaces=NS)
    return float(found[0].text) if found else None


class FakeSunat:
    def __init__(self, cert_pem, ruc="20000000001", credentials=None, polls_before_ready=0):
        self.cert_pem, self.ruc = cert_pem, ruc
        self.credentials = credentials or {(ruc + "MODDATOS", "moddatos")}
        self.api_client = ("cid", "sec")  # consulta de comprobantes (clientesextranet)
        self.gre_client = ("gid", "gsec")  # GRE (clientessol)
        self.polls_before_ready = polls_before_ready
        self._lock = threading.RLock()
        self.reset()
        outer = self

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, *args):  # silencioso
                pass

            def _reply(self, status, body, content_type):
                data = body if isinstance(body, bytes) else body.encode()
                self.send_response(status)
                self.send_header("Content-Type", content_type)
                self.send_header("Content-Length", str(len(data)))
                self.end_headers()
                self.wfile.write(data)

            def _handle(self, method):
                length = int(self.headers.get("Content-Length") or 0)
                body = self.rfile.read(length) if length else b""
                try:
                    with outer._lock:
                        status, payload, ctype = outer.dispatch(method, self.path, body, self.headers)
                except Fault as fault:
                    status, payload, ctype = outer.render_fault(self.path, fault)
                except Exception as e:  # noqa: BLE001  (error del simulador: se muestra, no se oculta)
                    outer.errors.append(repr(e))
                    status, payload, ctype = outer.render_fault(self.path, Fault("SIM99", "Error interno: %r" % e))
                self._reply(status, payload, ctype)

            def do_POST(self):
                self._handle("POST")

            def do_GET(self):
                self._handle("GET")

        self.httpd = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.httpd.daemon_threads = True
        self.thread = threading.Thread(target=self.httpd.serve_forever, daemon=True)
        self.thread.start()

    # ------------------------------------------------------------------ ciclo de vida
    @property
    def url(self):
        return "http://127.0.0.1:%d" % self.httpd.server_address[1]

    def stop(self):
        self.httpd.shutdown()
        self.httpd.server_close()

    def reset(self):
        with self._lock:
            self.errors = []     # errores internos del propio simulador (deben ser siempre vacíos)
            self.log = []        # (operación, detalle)
            self.files = set()   # archivos ya recibidos (duplicados)
            self.accepted = {}   # (tipo, serie, número) -> {"amount", "voided", "xml"}
            self.tickets = {}    # ticket -> {"cdr", "polls"}
            self.tokens = set()
            self.counter = 0

    def operations(self, name=None):
        return [entry for entry in self.log if name is None or entry[0] == name]

    # ------------------------------------------------------------------ enrutamiento
    def dispatch(self, method, path, body, headers):
        if path.endswith("/billService"):
            return self._soap(body, consult=False)
        if path.endswith("/billConsultService"):
            return self._soap(body, consult=True)
        if "/oauth2/token/" in path:
            return self._token(path, body)
        if path.endswith("/validarcomprobante"):
            return self._validate_cp(body, headers)
        if "/gem/comprobantes/envios/" in path:
            return self._gre_status(path, headers)
        if "/gem/comprobantes/" in path and method == "POST":
            return self._gre_send(path, body, headers)
        raise Fault("404", "ruta desconocida: %s" % path, 404)

    def render_fault(self, path, fault):
        if path.endswith(("/billService", "/billConsultService")):
            xml = ('<soap-env:Envelope xmlns:soap-env="%s"><soap-env:Body><soap-env:Fault>'
                   "<faultcode>soap-env:Client.%s</faultcode><faultstring>%s</faultstring>"
                   "</soap-env:Fault></soap-env:Body></soap-env:Envelope>" % (SOAP_ENV, fault.code, fault.message))
            return 500, xml, "text/xml"
        return fault.status, json.dumps({"cod": fault.code, "msg": fault.message}), "application/json"

    # ------------------------------------------------------------------ utilidades
    def _soap_response(self, operation, inner):
        xml = ('<soap-env:Envelope xmlns:soap-env="%s"><soap-env:Body><br:%sResponse '
               'xmlns:br="http://service.sunat.gob.pe">%s</br:%sResponse></soap-env:Body></soap-env:Envelope>'
               % (SOAP_ENV, operation, inner, operation))
        return 200, xml, "text/xml"

    @staticmethod
    def _unzip_single(zip_bytes, base):
        try:
            with zipfile.ZipFile(io.BytesIO(zip_bytes)) as z:
                names = z.namelist()
                if names != [base + ".xml"]:
                    raise Fault("0160", "El ZIP debe contener solo %s.xml (contiene %s)" % (base, names))
                return z.read(names[0])
        except zipfile.BadZipFile as e:
            raise Fault("0160", "El archivo ZIP es inválido") from e

    def _verify_signature(self, xml):
        try:
            root = etree.fromstring(xml)
            XMLVerifier().verify(root, x509_cert=self.cert_pem, expect_references=1)
        except Exception as e:  # noqa: BLE001
            return "Firma digital inválida: %s" % type(e).__name__
        return None

    def _cdr(self, base, code, description):
        xml = (
            '<ApplicationResponse xmlns:cac="%(cac)s" xmlns:cbc="%(cbc)s">'
            "<cac:DocumentResponse><cac:Response><cbc:ResponseCode>%(code)s</cbc:ResponseCode>"
            "<cbc:Description>%(desc)s</cbc:Description></cac:Response></cac:DocumentResponse>"
            "</ApplicationResponse>" % dict(NS, code=code, desc=description))
        buf = io.BytesIO()
        with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as z:
            z.writestr("R-%s.xml" % base, xml)
        return buf.getvalue()

    # ------------------------------------------------------------------ reglas de negocio
    def _check_document(self, root, tipo, serie, numero):
        errors = []
        doc_id = root.findtext("cbc:ID", namespaces=NS) or ""
        if doc_id.split("-")[0] != serie or int(doc_id.split("-")[-1] or 0) != int(numero):
            errors.append(("SIM01", "El ID del XML (%s) no coincide con el nombre del archivo" % doc_id))
        ruc = root.xpath("cac:AccountingSupplierParty/cac:Party/cac:PartyIdentification/cbc:ID",
                         namespaces=NS)
        if not ruc or ruc[0].text != self.ruc:
            errors.append(("SIM02", "El RUC del emisor no coincide con el del archivo"))
        lines = root.xpath(LINES)
        if not lines:
            errors.append(("SIM03", "El comprobante no tiene líneas"))
        base = _money(root, "cac:LegalMonetaryTotal/cbc:LineExtensionAmount")
        payable = _money(root, "cac:LegalMonetaryTotal/cbc:PayableAmount")
        tax = _money(root, "cac:TaxTotal/cbc:TaxAmount") or 0.0
        lines_sum = sum(float(x.text) for x in root.xpath(LINES + "/cbc:LineExtensionAmount", namespaces=NS))
        if base is None or payable is None:
            errors.append(("SIM04", "Faltan los totales (LegalMonetaryTotal)"))
        else:
            if abs(lines_sum - base) > 0.01 * max(len(lines), 1):
                errors.append(("SIM05", "La suma de las líneas (%.2f) no coincide con el total (%.2f)" % (
                    lines_sum, base)))
            if abs(base + tax - payable) > 0.02:
                errors.append(("SIM06", "Base + impuestos (%.2f) no coincide con el importe a pagar (%.2f)" % (
                    base + tax, payable)))
        for sub in root.xpath("cac:TaxTotal/cac:TaxSubtotal", namespaces=NS):
            code = (sub.findtext("cac:TaxCategory/cac:TaxScheme/cbc:ID", namespaces=NS) or "")
            taxable = float(sub.findtext("cbc:TaxableAmount", namespaces=NS) or 0)
            amount = float(sub.findtext("cbc:TaxAmount", namespaces=NS) or 0)
            if code == "1000" and abs(taxable * 0.18 - amount) > 0.02:
                errors.append(("SIM07", "El IGV (%.2f) no es el 18%% de la base (%.2f)" % (amount, taxable)))
        return errors, payable

    def _soap(self, body, consult):
        envelope = etree.fromstring(body)
        user = envelope.findtext(".//{%s}Username" % WSSE)
        password = envelope.findtext(".//{%s}Password" % WSSE)
        if (user, password) not in self.credentials:
            raise Fault("0102", "Usuario o contraseña incorrectos")
        operation = _local(envelope.find("{%s}Body" % SOAP_ENV)[0])
        node = envelope.find(".//{%s}Body" % SOAP_ENV)[0]
        text = lambda tag: node.findtext(".//" + tag)  # noqa: E731
        self.log.append((operation, text("fileName") or text("ticket") or text("numeroComprobante")))
        if operation == "sendBill":
            return self._send_bill(text("fileName"), text("contentFile"))
        if operation == "sendSummary":
            return self._send_summary(text("fileName"), text("contentFile"))
        if operation == "getStatus":
            return self._get_status(text("ticket"))
        if operation == "getStatusCdr" and consult:
            return self._get_status_cdr(text("tipoComprobante"), text("serieComprobante"),
                                        text("numeroComprobante"))
        raise Fault("0151", "Operación no soportada: %s" % operation)

    def _send_bill(self, filename, content):
        match = BILL_FILE.match((filename or "").removesuffix(".zip")) if (filename or "").endswith(".zip") else None
        if not match:
            raise Fault("0151", "El nombre del archivo ZIP es incorrecto: %s" % filename)
        ruc, tipo, serie, numero = match.groups()
        base = filename[:-4]
        if base in self.files:
            raise Fault("1033", "El comprobante fue registrado previamente con otros datos")
        xml = self._unzip_single(base64.b64decode(content or ""), base)
        self.files.add(base)
        errors = []
        signature_error = self._verify_signature(xml)
        if signature_error:
            errors.append(("SIM08", signature_error))
        root = etree.fromstring(xml)
        doc_errors, payable = self._check_document(root, tipo, serie, numero)
        errors += doc_errors
        if errors:
            code, message = errors[0]
            return self._soap_response("sendBill", "<applicationResponse>%s</applicationResponse>" % (
                base64.b64encode(self._cdr(base, code, message)).decode()))
        self.accepted[(tipo, serie, int(numero))] = {"amount": payable, "voided": False}
        cdr = self._cdr(base, "0", "El comprobante numero %s-%s, ha sido aceptado" % (serie, numero))
        return self._soap_response("sendBill", "<applicationResponse>%s</applicationResponse>" % (
            base64.b64encode(cdr).decode()))

    def _send_summary(self, filename, content):
        match = SUMMARY_FILE.match((filename or "").removesuffix(".zip")) if (filename or "").endswith(".zip") else None
        if not match:
            raise Fault("0151", "El nombre del archivo ZIP es incorrecto: %s" % filename)
        kind = match.group(2)
        base = filename[:-4]
        if base in self.files:
            raise Fault("1033", "El resumen fue registrado previamente")
        xml = self._unzip_single(base64.b64decode(content or ""), base)
        self.files.add(base)
        root = etree.fromstring(xml)
        signature_error = self._verify_signature(xml)
        problem = ("SIM08", signature_error) if signature_error else self._check_summary(root, kind, base)
        cdr = self._cdr(base, *(problem or ("0", "El resumen %s ha sido aceptado" % base)))
        self.counter += 1
        ticket = "2026%08d" % self.counter
        self.tickets[ticket] = {"cdr": cdr, "polls": 0}
        return self._soap_response("sendSummary", "<ticket>%s</ticket>" % ticket)

    def _check_summary(self, root, kind, base):
        expected = "SummaryDocuments" if kind == "RC" else "VoidedDocuments"
        if _local(root) != expected:
            return ("SIM09", "El archivo %s debe contener %s" % (base, expected))
        if (root.findtext("{%s}ID" % NS["cbc"]) or "") != base.split("-", 1)[1]:
            return ("SIM01", "El ID del XML no coincide con el nombre del archivo")
        changes = []
        if kind == "RA":
            for line in root.xpath("sac:VoidedDocumentsLine", namespaces=NS):
                key = (line.findtext("cbc:DocumentTypeCode", namespaces=NS),
                       line.findtext("sac:DocumentSerialID", namespaces=NS),
                       int(line.findtext("sac:DocumentNumberID", namespaces=NS)))
                if key not in self.accepted:
                    return ("SIM04", "El comprobante %s-%s no existe o no fue aceptado" % key[1:])
                changes.append((key, "void"))
        else:
            for line in root.xpath("sac:SummaryDocumentsLine", namespaces=NS):
                serie, _sep, numero = (line.findtext("cbc:ID", namespaces=NS) or "").partition("-")
                key = ("03", serie, int(numero))
                condition = line.findtext("cac:Status/cbc:ConditionCode", namespaces=NS)
                if condition == "3":
                    if key not in self.accepted:
                        return ("SIM04", "La boleta %s-%s no existe" % (serie, numero))
                    changes.append((key, "void"))
                else:
                    if key in self.accepted:
                        return ("SIM03", "La boleta %s-%s ya fue informada" % (serie, numero))
                    amount = float(line.findtext("sac:TotalAmount", namespaces=NS) or
                                   line.findtext("cbc:TotalAmount", namespaces=NS) or 0)
                    changes.append((key, amount))
        for key, change in changes:
            if change == "void":
                self.accepted[key]["voided"] = True
            else:
                self.accepted[key] = {"amount": change, "voided": False}
        return None

    def _get_status(self, ticket):
        entry = self.tickets.get(ticket)
        if entry is None:
            raise Fault("0125", "El ticket %s no existe" % ticket)
        if entry["polls"] < self.polls_before_ready:
            entry["polls"] += 1
            return self._soap_response("getStatus", "<status><statusCode>98</statusCode></status>")
        return self._soap_response("getStatus", "<status><statusCode>0</statusCode><content>%s</content></status>"
                                   % base64.b64encode(entry["cdr"]).decode())

    def _get_status_cdr(self, tipo, serie, numero):
        info = self.accepted.get((tipo, serie, int(numero)))
        if not info:
            return self._soap_response("getStatusCdr", "<status><statusCode>0127</statusCode>"
                                                       "<statusMessage>El comprobante no existe</statusMessage></status>")
        cdr = self._cdr("%s-%s-%s-%s" % (self.ruc, tipo, serie, numero), "0", "Comprobante aceptado")
        return self._soap_response("getStatusCdr", "<status><statusCode>0004</statusCode>"
                                                   "<statusMessage>El comprobante existe y fue aceptado</statusMessage>"
                                                   "<content>%s</content></status>" % base64.b64encode(cdr).decode())

    # ------------------------------------------------------------------ REST: token, consulta, GRE
    def _token(self, path, body):
        form = {k: v[0] for k, v in parse_qs(body.decode()).items()}
        client_id = path.split("/")[-4]
        self.log.append(("token", client_id))
        if "/clientessol/" in path:
            expected, ok = self.gre_client, (form.get("username"), form.get("password")) in self.credentials
        else:
            expected, ok = self.api_client, form.get("grant_type") == "client_credentials"
        if not (ok and client_id == expected[0] and form.get("client_id") == expected[0]
                and form.get("client_secret") == expected[1]):
            raise Fault("401", "invalid_client", 401)
        token = uuid.uuid4().hex
        self.tokens.add(token)
        return 200, json.dumps({"access_token": token, "token_type": "JWT", "expires_in": 3600}), "application/json"

    def _authorize(self, headers):
        token = (headers.get("Authorization") or "").removeprefix("Bearer ")
        if token not in self.tokens:
            raise Fault("401", "Unauthorized", 401)

    def _validate_cp(self, body, headers):
        self._authorize(headers)
        data = json.loads(body)
        self.log.append(("validarcomprobante", "%s-%s" % (data["numeroSerie"], data["numero"])))
        info = self.accepted.get((data["codComp"], data["numeroSerie"], int(data["numero"])))
        if info is None or abs(info["amount"] - float(data["monto"])) > 0.01:
            state = "0"
        else:
            state = "2" if info["voided"] else "1"
        return 200, json.dumps({"success": True, "data": {
            "estadoCp": state, "estadoRuc": "00", "condDomiRuc": "00"}}), "application/json"

    def _gre_send(self, path, body, headers):
        self._authorize(headers)
        base = path.rstrip("/").split("/")[-1]
        self.log.append(("gre_send", base))
        archivo = json.loads(body)["archivo"]
        zip_bytes = base64.b64decode(archivo["arcGreZip"])
        if not GRE_FILE.match(base) or archivo["nomArchivo"] != base + ".zip":
            raise Fault("1033", "Nombre de archivo incorrecto", 400)
        if hashlib.sha256(zip_bytes).hexdigest() != archivo["hashZip"]:
            raise Fault("1034", "El hash del ZIP no coincide", 400)
        if base in self.files:
            raise Fault("1035", "La guía ya fue enviada", 400)
        xml = self._unzip_single(zip_bytes, base)
        self.files.add(base)
        root = etree.fromstring(xml)
        problem = self._verify_signature(xml)
        serie, numero = GRE_FILE.match(base).groups()[1:]
        gre_id = root.findtext("cbc:ID", namespaces=NS) or ""
        if not problem and (_local(root) != "DespatchAdvice" or gre_id != "%s-%s" % (serie, int(numero))
                            and gre_id != "%s-%s" % (serie, numero)):
            problem = "SIM01 El ID de la guía (%s) no coincide con el nombre del archivo" % gre_id
        if not problem and not root.xpath("cac:DespatchLine", namespaces=NS):
            problem = "SIM03 La guía no tiene bienes"
        code, description = ("0", "La guía %s ha sido aceptada" % gre_id) if not problem else (
            problem.split(" ", 1)[0], problem.split(" ", 1)[1])
        self.counter += 1
        ticket = "9%09d" % self.counter
        self.tickets[ticket] = {"cdr": self._cdr(base, code, description), "polls": 0}
        return 200, json.dumps({"numTicket": ticket}), "application/json"

    def _gre_status(self, path, headers):
        self._authorize(headers)
        ticket = path.rstrip("/").split("/")[-1]
        self.log.append(("gre_status", ticket))
        entry = self.tickets.get(ticket)
        if entry is None:
            raise Fault("404", "ticket inexistente", 404)
        if entry["polls"] < self.polls_before_ready:
            entry["polls"] += 1
            return 200, json.dumps({"codRespuesta": "98"}), "application/json"
        return 200, json.dumps({"codRespuesta": "0", "arcCdr": base64.b64encode(entry["cdr"]).decode(),
                                "indCdrGenerado": "1"}), "application/json"
