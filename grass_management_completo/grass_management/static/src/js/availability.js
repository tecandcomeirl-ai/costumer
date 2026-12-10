/** @odoo-module **/
import { Component, onWillStart, onWillUnmount, useState } from "@odoo/owl";
import { registry } from "@web/core/registry";
import { useService } from "@web/core/utils/hooks";

const REFRESH_MS = 30000;

function addDays(dateStr, days) {
    const [y, m, d] = dateStr.split("-").map(Number);
    const date = new Date(y, m - 1, d + days);
    const pad = (n) => String(n).padStart(2, "0");
    return `${date.getFullYear()}-${pad(date.getMonth() + 1)}-${pad(date.getDate())}`;
}

export class GrassAvailability extends Component {
    static template = "grass_management.Availability";
    static props = ["*"];

    setup() {
        this.orm = useService("orm");
        this.action = useService("action");
        this.state = useState({ date: false, data: null });
        this.destroyed = false;
        onWillStart(() => this.load());
        this.timer = setInterval(() => this.load(), REFRESH_MS);
        onWillUnmount(() => {
            this.destroyed = true;
            clearInterval(this.timer);
        });
    }

    async load() {
        const requested = this.state.date || false;
        const data = await this.orm.call("grass.reservation", "get_availability", [requested]);
        if (this.destroyed || (this.state.date || false) !== requested) {
            return;
        }
        this.state.data = data;
        this.state.date = data.date;
    }

    async shiftDay(days) {
        this.state.date = addDays(this.state.date, days);
        await this.load();
    }

    async goToday() {
        this.state.date = false;
        await this.load();
    }

    async onDateChange(ev) {
        if (ev.target.value) {
            this.state.date = ev.target.value;
            await this.load();
        }
    }

    onCellClick(court, cell) {
        if (cell.reservation_id) {
            this.action.doAction({
                type: "ir.actions.act_window",
                res_model: "grass.reservation",
                res_id: cell.reservation_id,
                views: [[false, "form"]],
                target: "current",
            });
        } else if (cell.status === "free") {
            this.action.doAction({
                type: "ir.actions.act_window",
                res_model: "grass.reservation",
                views: [[false, "form"]],
                target: "current",
                context: {
                    default_court_id: court.id,
                    default_start_datetime: cell.start,
                    default_duration_minutes: 60,
                },
            });
        }
    }
}

registry.category("actions").add("grass_management.availability", GrassAvailability);
