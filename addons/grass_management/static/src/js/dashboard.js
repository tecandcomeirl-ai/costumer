/** @odoo-module **/
import { Component, onWillStart, onWillUnmount, useState } from "@odoo/owl";
import { registry } from "@web/core/registry";
import { useService } from "@web/core/utils/hooks";

const COLORS = ["#2f7fd1", "#f08a1c", "#2e9d57", "#d9433b", "#8a63d2", "#17a2b8"];
const REFRESH_MS = 60000;

export class GrassDashboard extends Component {
    static template = "grass_management.Dashboard";
    static props = ["*"];

    setup() {
        this.orm = useService("orm");
        this.state = useState({ data: null, days: 14 });
        this.destroyed = false;
        onWillStart(() => this.load());
        this.timer = setInterval(() => this.load(), REFRESH_MS);
        onWillUnmount(() => {
            this.destroyed = true;
            clearInterval(this.timer);
        });
    }

    async load() {
        const data = await this.orm.call("grass.dashboard", "get_data", [this.state.days]);
        if (!this.destroyed) {
            this.state.data = data;
        }
    }

    async setDays(days) {
        this.state.days = days;
        await this.load();
    }

    money(value) {
        const { symbol, position, decimals } = this.state.data.currency;
        const text = Number(value || 0).toFixed(decimals);
        return position === "after" ? `${text} ${symbol}` : `${symbol} ${text}`;
    }

    hours(minutes) {
        const total = Math.round(minutes || 0);
        return `${Math.floor(total / 60)} h ${String(total % 60).padStart(2, "0")} min`;
    }

    color(index) {
        return COLORS[index % COLORS.length];
    }

    get dayMax() {
        return Math.max(1, ...this.state.data.income_by_day.map((d) => d.rentals + d.products));
    }

    barPct(value) {
        return (100 * value) / this.dayMax;
    }

    maxOf(list) {
        return Math.max(1, ...list.map((i) => i.value));
    }

    widthPct(value, list) {
        return (100 * value) / this.maxOf(list);
    }

    get rentalTotal() {
        const { rentals, products } = this.state.data.rental_vs_products;
        return rentals + products;
    }

    get donutStyle() {
        const { rentals } = this.state.data.rental_vs_products;
        if (!this.rentalTotal) {
            return "background: #d8dbe0";
        }
        const share = (100 * rentals) / this.rentalTotal;
        return `background: conic-gradient(${COLORS[0]} 0 ${share}%, ${COLORS[1]} ${share}% 100%)`;
    }

    share(value) {
        return this.rentalTotal ? ((100 * value) / this.rentalTotal).toFixed(1) : "0.0";
    }
}

registry.category("actions").add("grass_management.dashboard", GrassDashboard);
