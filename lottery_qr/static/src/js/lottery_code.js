/** @odoo-module **/

// Mismo alfabeto y algoritmo que `lottery.ticket._code_from_uuid` (models/lottery_ticket.py).
// 32 símbolos (5 bits cada uno): sin I, O, 0 ni 1.
const ALPHABET = "ABCDEFGHJKLMNPQRSTUVWXYZ23456789";
const CODE_LENGTH = 10;
const CODE_STEP = 0x9e3779b97f4a7n; // separa los códigos de los tickets 2, 3... de una misma orden
const MODULO = 1n << 50n;

/** Código del ticket número `index` (0, 1, 2...) de una orden, o null si el UUID no es válido. */
export function lotteryCodeFromUuid(uuid, index = 0) {
    const digits = (uuid || "").replace(/-/g, "").slice(0, 13);
    if (!/^[0-9a-fA-F]+$/.test(digits)) {
        return null;
    }
    let number = (BigInt("0x" + digits) + BigInt(index) * CODE_STEP) % MODULO;
    const chars = [];
    for (let i = 0; i < CODE_LENGTH; i++) {
        chars.push(ALPHABET[Number(number & 31n)]);
        number >>= 5n;
    }
    return chars.reverse().join("");
}

export function formatLotteryCode(code) {
    return code ? `${code.slice(0, 5)}-${code.slice(5)}` : "";
}

/** Cantidad de tickets de una compra. Debe coincidir con `lottery.campaign._ticket_quantity` del servidor. */
export function lotteryTicketQuantity(campaign, basis) {
    basis = Math.round(basis * 100) / 100;
    if (basis <= 0 || basis < campaign.min_amount) {
        return 0;
    }
    if (campaign.ticket_mode === "per_order") {
        return 1;
    }
    const quantity = Math.floor(basis / campaign.amount_per_ticket + 1e-9);
    return Math.min(quantity, campaign.max_tickets_per_order);
}
