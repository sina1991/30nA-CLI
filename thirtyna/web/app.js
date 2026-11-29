"use strict";

const $ = id => document.getElementById(id);
const pages = {system: "Dashboard", tunnels: "Tunnels", ports: "Ports",
               hosts: "Hosts", services: "Services", telegram: "Telegram"};
const details = document.createElement("dialog");
document.body.append(details);
let page = "system";
let generation = 0;
let writing = false;
let pending;

function node(tag, text) {
    const element = document.createElement(tag);
    if (text !== undefined) element.textContent = text;
    return element;
}

function button(text, handler, parent) {
    const element = node("button", text);
    element.type = "button";
    element.addEventListener("click", handler);
    parent.append(element);
    return element;
}

async function api(path, data) {
    const options = data ? {
        method: "POST", headers: {"Content-Type": "application/json", "X-30na-Action": "1"},
        body: JSON.stringify(data)
    } : {};
    const response = await fetch("/api/" + path, options);
    const body = await response.json();
    if (!response.ok) throw new Error(body.error);
    return body;
}

function commandOutput(result) {
    return [result.output.trim(), result.error.trim(), result.truncated ? "Output truncated." : "",
            "Exit code " + result.code].filter(Boolean).join("\n");
}

function showDetails(record) {
    const fields = node("dl");
    for (const [key, value] of Object.entries(record)) {
        fields.append(node("dt", key.replaceAll("_", " ")), node("dd", String(value ?? "—")));
    }
    details.replaceChildren(node("h2", "Details"), fields);
    button("Close", () => details.close(), details);
    details.showModal();
}

function table(container, headers, records, cells, actions) {
    const filter = node("input");
    filter.type = "search";
    filter.placeholder = "Filter rows";
    filter.setAttribute("aria-label", "Filter rows");
    const toolbar = node("div");
    toolbar.className = "toolbar";
    toolbar.append(filter);
    container.append(toolbar);
    const wrap = node("div");
    wrap.className = "table-wrap";
    const grid = node("table");
    const tr = node("tr");
    let sortColumn = -1;
    let direction = 1;
    const body = node("tbody");
    function renderRows() {
        const query = filter.value.toLowerCase();
        const matches = records.map(record => [record, cells(record)])
            .filter(([, values]) => values.join(" ").toLowerCase().includes(query));
        if (sortColumn >= 0) matches.sort(([, a], [, b]) =>
            direction * String(a[sortColumn]).localeCompare(String(b[sortColumn]), undefined, {numeric: true}));
        body.replaceChildren();
        for (const [record, values] of matches) {
            const row = node("tr");
            for (const value of values) row.append(node("td", value ?? "—"));
            const controls = node("td");
            button("Details", () => showDetails(record), controls);
            if (actions) actions(record, controls);
            row.append(controls);
            body.append(row);
        }
    }
    headers.forEach((title, index) => {
        const cell = node("th");
        button(title, () => {
            direction = sortColumn === index ? -direction : 1;
            sortColumn = index;
            renderRows();
        }, cell);
        tr.append(cell);
    });
    tr.append(node("th", "Actions"));
    const head = node("thead");
    head.append(tr);
    grid.append(head, body);
    wrap.append(grid);
    container.append(wrap);
    filter.addEventListener("input", renderRows);
    renderRows();
    return toolbar;
}

function form(title, description, action, initial, fields = []) {
    if (writing) return;
    $("form-title").textContent = title;
    $("form-description").textContent = description;
    $("fields").replaceChildren();
    for (const [name, label, options] of fields) {
        const field = node(options ? "select" : "input");
        field.name = name;
        field.required = name !== "bind";
        if (options) for (const value of options) field.append(node("option", value));
        const wrapper = node("label", label);
        wrapper.append(field);
        $("fields").append(wrapper);
    }
    pending = {action, ...initial};
    $("dialog").showModal();
}

$("cancel").onclick = () => $("dialog").close();
$("form").onsubmit = async event => {
    event.preventDefault();
    if (writing) return;
    const data = {...pending, ...Object.fromEntries(new FormData(event.currentTarget))};
    $("dialog").close();
    writing = true;
    $("notice").textContent = "Running " + data.action + "…";
    $("result").hidden = true;
    try {
        const result = await api("action", data);
        await load(page);
        $("result").textContent = commandOutput(result);
        $("result").hidden = false;
    } catch (error) {
        $("notice").textContent = error.message;
    } finally {
        writing = false;
    }
};

function serviceActions(record, controls) {
    for (const action of ["logs", "start", "stop", "restart"]) {
        button(action, () => form(action + " service", record.unit, "service-" + action, {unit: record.unit}), controls);
    }
}

function hostRows(output) {
    return output.trim().split("\n").filter(Boolean).map(line => {
        const [id, type, address, ...interfaces] = line.trim().split(/\s+/);
        return {id, type, address, interfaces: interfaces.join(" ")};
    });
}

function serviceRows(output) {
    return output.trim().split("\n").filter(Boolean).flatMap(line => {
        const [unit, load, active, sub] = line.trim().replace(/^●\s+/, "").split(/\s+/);
        return unit.endsWith(".service") ? [{unit, load, active, sub}] : [];
    });
}

function dashboardCard(container, title, target, result, rows, headers, cells) {
    const card = node("section");
    card.className = "dashboard-card";
    const heading = node("div");
    heading.className = "card-heading";
    heading.append(node("h2", result ? title + " · " + rows.length : title));
    button("Open", () => load(target), heading);
    card.append(heading);
    if (!result) {
        card.append(node("p", "Status unavailable."));
    } else if (!rows.length) {
        card.append(node("p", "No entries."));
    } else {
        const wrap = node("div");
        wrap.className = "table-wrap";
        const grid = node("table");
        const head = node("thead");
        const labels = node("tr");
        for (const label of headers) labels.append(node("th", label));
        head.append(labels);
        const body = node("tbody");
        for (const value of rows) {
            const line = node("tr");
            for (const cell of cells(value)) line.append(node("td", cell ?? "—"));
            body.append(line);
        }
        grid.append(head, body);
        wrap.append(grid);
        card.append(wrap);
    }
    container.append(card);
}

function renderDashboard(results) {
    const content = $("content");
    content.replaceChildren();
    const {system, hosts, tunnels, ports, services, telegram} = results;
    const fields = node("dl");
    if (system?.code === 0) {
        const values = system.output.trim().split("\n");
        $("host").textContent = values[0] || "";
        ["Hostname", "OS", "Kernel", "Uptime", "CPU", "RAM", "Disk", "Interface IPs"].forEach((key, i) =>
            fields.append(node("dt", key), node("dd", values[i] || "—")));
    } else {
        fields.append(node("dt", "System"), node("dd", "Status unavailable."));
    }
    content.append(fields);
    const cards = node("div");
    cards.className = "dashboard-grid";
    const parsed = (result, parse) => {
        if (result?.code !== 0 || result.truncated) return null;
        try {
            return parse(result.output);
        } catch {
            return null;
        }
    };
    const hostList = parsed(hosts, hostRows);
    const readyTunnels = parsed(tunnels, output => JSON.parse(output).filter(row => row.state === "ready"));
    const listeningPorts = parsed(ports, JSON.parse);
    const activeServices = parsed(services, output => serviceRows(output).filter(row => row.active === "active"));
    dashboardCard(cards, "Registered hosts", "hosts", hostList, hostList ?? [],
        ["ID", "Type", "Address"], row => [row.id, row.type, row.address]);
    dashboardCard(cards, "Ready tunnels", "tunnels", readyTunnels, readyTunnels ?? [],
        ["Source", "Destination", "Mode"], row => [row.source, row.destination, row.mode]);
    dashboardCard(cards, "Listening and bound ports", "ports", listeningPorts, listeningPorts ?? [],
        ["Port", "Protocol", "Bind", "Service"], row => [row.port, row.protocol, row.address, row.name]);
    dashboardCard(cards, "Active services", "services", activeServices, activeServices ?? [],
        ["Unit", "State"], row => [row.unit, row.sub]);
    const bot = node("section");
    bot.className = "dashboard-card";
    const heading = node("div");
    heading.className = "card-heading";
    heading.append(node("h2", "Telegram"));
    button("Open", () => load("telegram"), heading);
    const state = telegram?.output.match(/^\s*Active:\s*(.+)$/m)?.[1];
    bot.append(heading, node("p", state || "Status unavailable."));
    cards.append(bot);
    content.append(cards);
}

function render(target, result, secondary) {
    const content = $("content");
    content.replaceChildren();
    if (result.code !== 0 && target !== "telegram") {
        content.append(node("pre", commandOutput(result)));
        return;
    }
    if (target === "tunnels") {
        const rows = JSON.parse(result.output);
        const toolbar = table(content, ["Source", "Destination", "Mode", "State"], rows,
            row => [row.source, row.destination, row.mode, row.state], (row, controls) => {
                for (const action of row.persistent ? ["start", "stop", "restart", "delete"] : ["stop"]) {
                    button(action, () => form(action + " tunnel", row.source + " → " + row.destination,
                        "tunnel-" + action, {id: row.id}), controls);
                }
            });
        button("Add tunnel", () => form("Add tunnel", "Forward tunnels are persistent. Leave Bind empty for loopback.",
            "tunnel-add", {}, [["mode", "Mode", ["forward", "reverse"]], ["remote_id", "Remote host ID"],
                ["local_port", "Local port"], ["remote_port", "Remote port"], ["bind", "Bind IP (optional)"]]), toolbar);
    } else if (target === "ports") {
        table(content, ["Port", "Protocol", "Bind", "Service", "Destination"], JSON.parse(result.output),
            row => [row.port, row.protocol, row.address, row.name, row.destination]);
    } else if (target === "hosts") {
        const rows = hostRows(result.output);
        const toolbar = table(content, ["ID", "Type", "Address"], rows, row => [row.id, row.type, row.address],
            (row, controls) => {
                if (row.type === "REMOTE") button("Remove", () => form("Remove host", row.address,
                    "host-remove", {address: row.address}), controls);
            });
        button("Add host", () => form("Add host", "The remote must already accept the management SSH key.",
            "host-add", {}, [["address", "Domain or IP"]]), toolbar);
    } else if (target === "services") {
        const rows = serviceRows(result.output);
        table(content, ["Unit", "Load", "Active", "State"], rows, row => [row.unit, row.load, row.active, row.sub], serviceActions);
    } else if (target === "telegram") {
        for (const [title, unit, status] of [
            ["Bot service", "30na-telegram.service", result],
            ["SSH relay service", "30na-telegram-tunnel.service", secondary],
        ]) {
            const controls = node("div");
            controls.className = "toolbar";
            serviceActions({unit}, controls);
            content.append(node("h2", title), node("pre", commandOutput(status)), controls);
        }
    }
}

async function load(target) {
    const ticket = ++generation;
    page = target;
    $("title").textContent = pages[page];
    $("notice").textContent = "Loading…";
    $("content").replaceChildren();
    $("result").hidden = true;
    for (const item of $("nav").children) {
        if (item.dataset.page === target) item.setAttribute("aria-current", "page");
        else item.removeAttribute("aria-current");
    }
    try {
        if (target === "system") {
            const keys = Object.keys(pages);
            const results = await Promise.allSettled(keys.map(key => api(key)));
            if (ticket !== generation) return;
            renderDashboard(Object.fromEntries(keys.map((key, index) => [
                key, results[index].status === "fulfilled" ? results[index].value : null
            ])));
        } else {
            const [result, secondary] = await Promise.all(
                target === "telegram" ? [api(target), api("telegram-tunnel")] : [api(target)]);
            if (ticket !== generation) return;
            render(target, result, secondary);
        }
        $("notice").textContent = "Updated " + new Date().toLocaleTimeString();
    } catch (error) {
        if (ticket === generation) $("notice").textContent = error.message;
    }
}

for (const [key, title] of Object.entries(pages)) {
    button(title, () => load(key), $("nav")).dataset.page = key;
}
$("refresh").onclick = () => load(page);
load(page);
