/** @odoo-module **/
import { Component, onWillStart, useState } from "@odoo/owl";
import { registry } from "@web/core/registry";
import { useService } from "@web/core/utils/hooks";

// randomUUID no existe en HTTP sin certificado (red local), por eso se genera la clave a mano.
const newKey = () => Date.now().toString(36) + Math.random().toString(36).slice(2, 12);

export class GrassPos extends Component {
    static template = "grass_management.Pos";
    static props = ["*"];

    setup() {
        this.orm = useService("orm");
        this.action = useService("action");
        this.notification = useService("notification");
        this.state = useState({
            data: null,
            categoryId: 0,
            search: "",
            cart: [], // [{ id, qty }]
            discount: 0,
            mode: "now",
            methodId: 0,
            reference: "",
            reservationId: 0,
            partner: null,
            partnerQuery: "",
            partnerResults: [],
            printReceipt: true,
            busy: false,
            key: newKey(),
        });
        onWillStart(() => this.load());
    }

    async load() {
        const data = await this.orm.call("grass.sale", "get_pos_data", []);
        this.state.data = data;
        if (!this.state.methodId && data.methods.length) {
            this.state.methodId = data.methods[0].id;
        }
    }

    async openCash() {
        const action = await this.orm.call("grass.cash.session", "action_open_cash", []);
        await this.action.doAction(action);
    }

    // ---- catálogo -------------------------------------------------------
    get products() {
        const { data, categoryId, search } = this.state;
        const term = search.trim().toLowerCase();
        return data.products.filter(
            (p) =>
                (!categoryId || p.categ_id === categoryId) &&
                (!term || p.name.toLowerCase().includes(term) || p.code.toLowerCase().includes(term))
        );
    }

    productById(id) {
        return this.state.data.products.find((p) => p.id === id);
    }

    isUnavailable(product) {
        return product.status === "out" && !this.state.data.allow_negative;
    }

    statusLabel(product) {
        return { out: "Agotado", low: "Stock bajo" }[product.status] || "";
    }

    setCategory(id) {
        this.state.categoryId = id;
    }

    // ---- formato y cálculo (el servidor recalcula todo al cobrar) ----------
    money(value) {
        const { symbol, position, decimals } = this.state.data.currency;
        const text = Number(value || 0).toFixed(decimals);
        return position === "after" ? `${text} ${symbol}` : `${symbol} ${text}`;
    }

    round(value) {
        const f = 10 ** this.state.data.currency.decimals;
        return Math.round((value + Number.EPSILON) * f) / f;
    }

    lineTotal(product, qty) {
        const { tax } = this.state.data;
        const base = product.price * qty * (1 - this.state.discount / 100);
        const untaxed = this.round(base);
        return tax.included ? untaxed : this.round(untaxed + this.round((untaxed * tax.rate) / 100));
    }

    get cartLines() {
        return this.state.cart.map((line) => {
            const product = this.productById(line.id);
            return { product, qty: line.qty, total: this.lineTotal(product, line.qty) };
        });
    }

    get total() {
        return this.cartLines.reduce((sum, line) => sum + line.total, 0);
    }

    // ---- carrito ----------------------------------------------------------
    maxQty(product) {
        return product.storable && !this.state.data.allow_negative ? product.qty : Infinity;
    }

    add(product) {
        if (this.isUnavailable(product)) {
            return;
        }
        const line = this.state.cart.find((l) => l.id === product.id);
        const next = (line ? line.qty : 0) + 1;
        if (next > this.maxQty(product)) {
            this.notification.add(`Solo hay ${product.qty} de ${product.name}.`, { type: "warning" });
            return;
        }
        if (line) {
            line.qty = next;
        } else {
            this.state.cart.push({ id: product.id, qty: 1 });
        }
    }

    changeQty(productId, delta) {
        const line = this.state.cart.find((l) => l.id === productId);
        if (!line) {
            return;
        }
        const product = this.productById(productId);
        const next = line.qty + delta;
        if (next <= 0) {
            this.remove(productId);
        } else if (next > this.maxQty(product)) {
            this.notification.add(`Solo hay ${product.qty} de ${product.name}.`, { type: "warning" });
        } else {
            line.qty = next;
        }
    }

    remove(productId) {
        this.state.cart = this.state.cart.filter((l) => l.id !== productId);
    }

    clearCart() {
        this.state.cart = [];
        this.state.discount = 0;
        this.state.reference = "";
        this.state.reservationId = 0;
        this.state.partner = null;
        this.state.partnerQuery = "";
        this.state.partnerResults = [];
        this.state.mode = "now";
        this.state.key = newKey();
    }

    onDiscountInput(ev) {
        const max = this.state.data.max_discount;
        const value = Math.min(Math.max(parseFloat(ev.target.value) || 0, 0), max);
        this.state.discount = value;
        ev.target.value = value;
    }

    // ---- cliente y reserva ----------------------------------------------------
    async onPartnerInput(ev) {
        const query = ev.target.value;
        this.state.partnerQuery = query;
        if (query.trim().length < 2) {
            this.state.partnerResults = [];
            return;
        }
        const results = await this.orm.searchRead(
            "res.partner",
            ["|", "|", ["name", "ilike", query.trim()],
             ["phone", "ilike", query.trim()], ["vat", "ilike", query.trim()]],
            ["name", "phone"],
            { limit: 6 }
        );
        if (this.state.partnerQuery === query) {
            this.state.partnerResults = results;
        }
    }

    pickPartner(partner) {
        this.state.partner = { id: partner.id, name: partner.name };
        this.state.partnerQuery = "";
        this.state.partnerResults = [];
    }

    clearPartner() {
        this.state.partner = null;
    }

    onReservationChange(ev) {
        const id = parseInt(ev.target.value, 10) || 0;
        this.state.reservationId = id;
        const reservation = this.state.data.reservations.find((r) => r.id === id);
        if (reservation) {
            this.state.partner = { id: reservation.partner_id, name: reservation.partner };
        } else if (this.state.mode === "reservation") {
            this.state.mode = "now";
        }
    }

    setMode(mode) {
        if (mode === "reservation" && !this.state.reservationId) {
            this.notification.add("Seleccione primero la reserva.", { type: "warning" });
            return;
        }
        this.state.mode = mode;
    }

    get selectedMethod() {
        return this.state.data.methods.find((m) => m.id === this.state.methodId);
    }

    // ---- cobro -----------------------------------------------------------------
    get canCheckout() {
        const { cart, mode, reference, busy } = this.state;
        if (!cart.length || busy) {
            return false;
        }
        if (mode === "now") {
            const method = this.selectedMethod;
            return !!method && (!method.requires_reference || reference.trim() !== "");
        }
        return !!this.state.reservationId;
    }

    async checkout() {
        if (!this.canCheckout) {
            return;
        }
        this.state.busy = true;
        try {
            const result = await this.orm.call("grass.sale", "pos_checkout", [
                {
                    lines: this.state.cart.map((l) => ({ product_id: l.id, qty: l.qty })),
                    discount: this.state.discount,
                    partner_id: this.state.partner ? this.state.partner.id : false,
                    reservation_id: this.state.reservationId || false,
                    payment_mode: this.state.mode,
                    method_id: this.state.mode === "now" ? this.state.methodId : false,
                    reference: this.state.reference,
                    idempotency_key: this.state.key,
                },
            ]);
            this.notification.add(`Venta ${result.name} registrada: ${result.amount_total_label}.`, {
                type: "success",
            });
            const printReceipt = this.state.printReceipt;
            this.clearCart();
            await this.load();
            if (printReceipt) {
                const report = await this.orm.call("grass.sale", "action_print", [[result.sale_id]]);
                await this.action.doAction(report);
            }
        } finally {
            this.state.busy = false;
        }
    }
}

registry.category("actions").add("grass_management.pos", GrassPos);
