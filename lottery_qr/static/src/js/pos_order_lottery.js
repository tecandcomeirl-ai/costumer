/** @odoo-module **/
import { PosOrder } from "@point_of_sale/app/models/pos_order";
import { patch } from "@web/core/utils/patch";

patch(PosOrder.prototype, {
    // Extiende los datos del recibo para incluir campos de loteria
    get lottery_ticket_code() {
        return this.lottery_ticket_code || false;
    },
    get lottery_ticket_qr() {
        return this.lottery_ticket_qr || false;
    },
});
