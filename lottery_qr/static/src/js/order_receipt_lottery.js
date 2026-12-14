/** @odoo-module **/

import { patch } from "@web/core/utils/patch";
import { OrderReceipt } from "@point_of_sale/app/screens/receipt_screen/receipt/order_receipt";
import { generateQRCodeDataUrl } from "@point_of_sale/utils";
import { formatLotteryCode, lotteryCodeFromUuid, lotteryTicketQuantity } from "./lottery_code";

patch(OrderReceipt.prototype, {
    /**
     * Datos del sorteo para el recibo, o null si la orden no participa.
     * Los códigos se calculan en el POS a partir del UUID de la orden, sin esperar al servidor; al sincronizar,
     * el servidor crea los tickets con los mismos códigos y vuelve a validar las reglas (es quien decide).
     * Cualquier error devuelve null: el recibo nunca debe fallar por culpa del sorteo.
     */
    get lotteryTicket() {
        try {
            const order = this.order;
            if (this.props.basic_receipt || !order?.finalized) {
                return null;
            }
            const lines = order.lines || [];
            if (!lines.length || lines.some((line) => line.getQuantity() < 0)) {
                return null;
            }
            const today = (order.date_order?.toISODate && order.date_order.toISODate()) || null;
            const campaigns = (order.models["lottery.campaign"]?.getAll() || [])
                .filter((campaign) => campaign.state === "running")
                .sort((a, b) => a.id - b.id);
            for (const campaign of campaigns) {
                const productIds = new Set((campaign.product_ids || []).map((p) => p.id));
                const matching = lines.filter((line) => productIds.has(line.product_id?.id));
                if (!matching.length) {
                    continue;
                }
                if (today && (today < campaign.date_start || today > campaign.date_end)) {
                    continue;
                }
                const basis = matching.reduce((sum, line) => sum + line.priceIncl, 0);
                const quantity = lotteryTicketQuantity(campaign, basis);
                if (!quantity || (campaign.require_partner && !order.partner_id)) {
                    continue;
                }
                const codes = [];
                for (let index = 0; index < quantity; index++) {
                    codes.push(lotteryCodeFromUuid(order.uuid, index));
                }
                if (codes.some((code) => !code)) {
                    return null;
                }
                const baseUrl = order.config._base_url;
                return {
                    campaign: campaign.name,
                    codes: codes.map(formatLotteryCode),
                    qr: generateQRCodeDataUrl(`${baseUrl}/lottery/validate?code=${codes[0]}`),
                };
            }
            return null;
        } catch (error) {
            console.warn("lottery_qr: no se pudo preparar el ticket del recibo", error);
            return null;
        }
    },
});
