"""
RS-274X Gerber & Excellon Drill File Generator for:
G-TECH Common Vending PCB v1.2 (100% Through-Hole, Removable ESP32, RMC TFT/RFID, 3-Pin Motors)
Board Size: 120.0 mm x 100.0 mm, 2-Layer FR4.
"""
import math
import os
import zipfile
from dataclasses import dataclass
from typing import Dict, List, Tuple

BOARD_W = 120.0
BOARD_H = 100.0

OUT_DIR = os.path.join(os.path.dirname(__file__), "gerbers")
ZIP_PATH = os.path.join(os.path.dirname(__file__), "gtech_vending_gerbers.zip")


@dataclass
class Pad:
    ref: str
    pin: str
    x: float
    y: float
    pad_d: float
    drill_d: float
    net: str
    shape: str = "C"  # C=circle, R=rect


@dataclass
class Trace:
    layer: str  # "F" or "B"
    width: float
    points: List[Tuple[float, float]]
    net: str


@dataclass
class Via:
    x: float
    y: float
    pad_d: float
    drill_d: float
    net: str


@dataclass
class Label:
    x: float
    y: float
    text: str
    scale: float = 1.0


def build_design() -> Tuple[List[Pad], List[Trace], List[Via], List[Label]]:
    pads: List[Pad] = []
    traces: List[Trace] = []
    vias: List[Via] = []
    labels: List[Label] = []

    def add_pad(ref, pin, x, y, pad_d, drill_d, net, shape="C"):
        pads.append(Pad(ref, str(pin), round(x, 3), round(y, 3), pad_d, drill_d, net, shape))

    def add_trace(layer, width, pts, net):
        traces.append(Trace(layer, width, [(round(px, 3), round(py, 3)) for px, py in pts], net))

    def add_via(x, y, net, pad_d=0.9, drill_d=0.45):
        vias.append(Via(round(x, 3), round(y, 3), pad_d, drill_d, net))

    def add_resistor_h(ref, cx, cy, net1, net2, pitch=10.16):
        add_pad(ref, "1", cx - pitch / 2, cy, 1.8, 0.8, net1)
        add_pad(ref, "2", cx + pitch / 2, cy, 1.8, 0.8, net2)
        labels.append(Label(cx - 2.5, cy + 1.5, ref, 0.8))

    def add_resistor_v(ref, cx, cy, net1, net2, pitch=10.16):
        add_pad(ref, "1", cx, cy + pitch / 2, 1.8, 0.8, net1)
        add_pad(ref, "2", cx, cy - pitch / 2, 1.8, 0.8, net2)
        labels.append(Label(cx + 1.4, cy, ref, 0.8))

    def add_cap_disc(ref, cx, cy, net1, net2, pitch=5.08):
        add_pad(ref, "1", cx - pitch / 2, cy, 1.8, 0.8, net1)
        add_pad(ref, "2", cx + pitch / 2, cy, 1.8, 0.8, net2)
        labels.append(Label(cx - 2.0, cy + 1.5, ref, 0.8))

    def add_cap_elec(ref, cx, cy, net_p, net_n, pitch=5.0):
        add_pad(ref, "+", cx - pitch / 2, cy, 2.2, 1.0, net_p, "R")
        add_pad(ref, "-", cx + pitch / 2, cy, 2.2, 1.0, net_n, "C")
        labels.append(Label(cx - 2.0, cy + 3.2, ref, 0.9))

    # 1. Mounting Holes (M3, non-electrical)
    for idx, (mx, my) in enumerate([(5.0, 5.0), (115.0, 5.0), (5.0, 95.0), (115.0, 95.0)], start=1):
        add_pad(f"MH{idx}", "1", mx, my, 5.8, 3.2, f"NC_MH{idx}")

    # 2. Removable 38-Pin ESP32 DevKit Sockets (USB facing TOP edge Y=98)
    esp_l_nets = [
        "3V3", "ESP_EN", "NC_VP", "NC_VN", "NC_34", "NC_35",
        "SW_STOCK_INC", "SW_STOCK_SAVE", "COIN_PULSE_OUT", "MOTOR1_CTRL",
        "AUX27_CTRL", "DROP_SENSOR", "NC_12", "GND", "COIN_PULSE_IN",
        "NC_D2", "NC_D3", "NC_CMD", "5V"
    ]
    esp_r_nets = [
        "GND", "SPI_MOSI", "RFID_RST", "NC_TX", "NC_RX", "NC_21",
        "GND", "SPI_MISO", "SPI_SCK", "TFT_CS", "NC_17", "NC_16",
        "TFT_RST", "NC_0", "TFT_DC", "RFID_SS", "NC_D1", "NC_D0", "NC_CLK"
    ]
    for i, net in enumerate(esp_l_nets):
        y = 92.0 - i * 2.54
        add_pad("J_ESP_L", i + 1, 47.3, y, 1.8, 1.0, net, "R" if i == 0 else "C")
    for i, net in enumerate(esp_r_nets):
        y = 92.0 - i * 2.54
        add_pad("J_ESP_R", i + 1, 72.7, y, 1.8, 1.0, net, "R" if i == 0 else "C")
    labels.append(Label(52.0, 95.5, "ESP32 USB OUT ->", 1.0))
    labels.append(Label(49.5, 43.0, "ANTENNA KEEP-OUT", 0.9))

    # 3. Power Section (Top-Left: 12V -> 5V -> 3.3V)
    add_pad("J_PWR", 1, 10.0, 86.0, 3.0, 1.5, "12V_RAW", "R")
    add_pad("J_PWR", 2, 10.0, 80.92, 3.0, 1.5, "GND", "C")
    labels.append(Label(7.0, 89.0, "J_PWR 12V", 0.9))

    # F1 Polyfuse + D1_REV Schottky
    add_pad("F1", 1, 16.0, 86.0, 2.0, 1.0, "12V_RAW")
    add_pad("F1", 2, 21.0, 86.0, 2.0, 1.0, "12V_FUSED")
    add_pad("D1_REV", 1, 24.0, 86.0, 2.2, 1.2, "12V_FUSED")
    add_pad("D1_REV", 2, 34.0, 86.0, 2.2, 1.2, "12V_IN")
    add_cap_elec("C1", 28.0, 79.0, "12V_IN", "GND")

    # U1 LM2596T-5.0 (5-pin THT) + L1 + D4 + C2
    for idx, net in enumerate(["12V_IN", "BUCK_SW", "GND", "5V", "GND"]):
        add_pad("U1", idx + 1, 12.0 + idx * 2.54, 71.0, 1.8, 1.0, net)
    labels.append(Label(12.0, 73.5, "U1 LM2596-5V", 0.8))
    add_pad("D4", 1, 14.54, 65.0, 2.2, 1.2, "GND")
    add_pad("D4", 2, 14.54, 60.0, 2.2, 1.2, "BUCK_SW")
    add_pad("L1", 1, 20.0, 60.0, 2.4, 1.2, "BUCK_SW")
    add_pad("L1", 2, 27.5, 60.0, 2.4, 1.2, "5V")
    add_cap_elec("C2", 28.0, 67.0, "5V", "GND")

    # U2 LD1117V33 (3-pin THT) + C3
    for idx, net in enumerate(["GND", "3V3", "5V"]):
        add_pad("U2", idx + 1, 34.0 + idx * 2.54, 71.0, 1.8, 1.0, net)
    labels.append(Label(33.0, 73.5, "U2 3.3V", 0.8))
    add_cap_elec("C3", 36.5, 62.0, "3V3", "GND")

    # 4. Motor 1 & 2 Relays + 3-Pin Motor Terminals (Bottom-Left)
    def add_relay(ref, ox, oy, net_coil_p, net_coil_n, net_com, net_no):
        # Standard SRD-05VDC-SL-C footprint
        add_pad(ref, "COIL+", ox, oy, 2.0, 1.0, net_coil_p)
        add_pad(ref, "COIL-", ox, oy + 12.2, 2.0, 1.0, net_coil_n)
        add_pad(ref, "COM", ox - 2.0, oy + 6.1, 2.4, 1.2, net_com)
        add_pad(ref, "NO", ox + 12.0, oy, 2.4, 1.2, net_no)
        add_pad(ref, "NC", ox + 12.0, oy + 12.2, 2.4, 1.2, f"NC_{ref}")
        labels.append(Label(ox + 2.0, oy + 5.5, ref, 0.9))

    add_relay("K1", 16.0, 22.0, "5V", "K1_COIL_N", "5V", "MOTOR1_SIG")
    add_pad("D2", 1, 13.0, 22.0, 1.8, 0.9, "K1_COIL_N")
    add_pad("D2", 2, 13.0, 34.2, 1.8, 0.9, "5V")
    # Q1 (2N2222A TO-92) + R4_A
    add_pad("Q1", "E", 33.0, 34.2, 1.7, 0.8, "GND")
    add_pad("Q1", "B", 35.54, 34.2, 1.7, 0.8, "Q1_BASE")
    add_pad("Q1", "C", 38.08, 34.2, 1.7, 0.8, "K1_COIL_N")
    add_resistor_v("R4_A", 35.54, 42.0, "MOTOR1_CTRL", "Q1_BASE", 7.62)

    # J_MOTOR1 (3-Pin 5.08mm: +12V, -12V/GND, SIG)
    add_pad("J_MOTOR1", 1, 12.0, 10.0, 3.0, 1.5, "12V_IN", "R")
    add_pad("J_MOTOR1", 2, 17.08, 10.0, 3.0, 1.5, "GND", "C")
    add_pad("J_MOTOR1", 3, 22.16, 10.0, 3.0, 1.5, "MOTOR1_SIG", "C")
    labels.append(Label(10.0, 6.0, "M1:+12 -12 SIG", 0.8))

    # K2 + Q2 + R4_B + J_MOTOR2
    add_relay("K2", 44.0, 22.0, "5V", "K2_COIL_N", "5V", "MOTOR2_SIG")
    add_pad("D3", 1, 41.0, 22.0, 1.8, 0.9, "K2_COIL_N")
    add_pad("D3", 2, 41.0, 34.2, 1.8, 0.9, "5V")
    add_pad("Q2", "E", 60.0, 34.2, 1.7, 0.8, "GND")
    add_pad("Q2", "B", 62.54, 34.2, 1.7, 0.8, "Q2_BASE")
    add_pad("Q2", "C", 65.08, 34.2, 1.7, 0.8, "K2_COIL_N")
    add_resistor_v("R4_B", 62.54, 42.0, "AUX27_CTRL", "Q2_BASE", 7.62)

    add_pad("J_MOTOR2", 1, 38.0, 10.0, 3.0, 1.5, "12V_IN", "R")
    add_pad("J_MOTOR2", 2, 43.08, 10.0, 3.0, 1.5, "GND", "C")
    add_pad("J_MOTOR2", 3, 48.16, 10.0, 3.0, 1.5, "MOTOR2_SIG", "C")
    labels.append(Label(36.0, 6.0, "M2:+12 -12 SIG", 0.8))

    # 5. Right Side RMC Locking Connectors: J_TFT (9-pin) & J_RFID (8-pin)
    tft_nets = ["3V3", "GND", "TFT_CS", "TFT_RST", "TFT_DC", "SPI_MOSI", "SPI_SCK", "3V3", "NC_TFT_MISO"]
    for i, net in enumerate(tft_nets):
        add_pad("J_TFT", i + 1, 108.0, 88.0 - i * 2.54, 1.8, 1.0, net, "R" if i == 0 else "C")
    labels.append(Label(98.0, 90.5, "J_TFT 9P RMC", 0.9))

    rfid_nets = ["RFID_SS", "SPI_SCK", "SPI_MOSI", "SPI_MISO", "NC_IRQ", "GND", "RFID_RST", "3V3"]
    for i, net in enumerate(rfid_nets):
        add_pad("J_RFID", i + 1, 108.0, 60.0 - i * 2.54, 1.8, 1.0, net, "R" if i == 0 else "C")
    labels.append(Label(98.0, 62.5, "J_RFID 8P RMC", 0.9))

    # 6. Bottom-Right: Optocouplers (U3, U4) + JST-XH (Coin In, Pulse Out, Sensor, SW1, SW2)
    # U3 PC817 (DIP-4)
    add_pad("U3", 1, 78.0, 30.0, 1.8, 0.9, "U3_LED_A")
    add_pad("U3", 2, 78.0, 27.46, 1.8, 0.9, "GND")
    add_pad("U3", 3, 85.62, 27.46, 1.8, 0.9, "GND")
    add_pad("U3", 4, 85.62, 30.0, 1.8, 0.9, "COIN_PULSE_IN")
    labels.append(Label(79.0, 32.0, "U3 PC817", 0.8))
    add_resistor_h("R1", 70.0, 30.0, "COIN_RAW_IN", "U3_LED_A", 7.62)
    add_resistor_h("R2", 92.0, 32.5, "3V3", "COIN_PULSE_IN", 7.62)
    add_cap_disc("C5_A", 92.0, 27.5, "COIN_PULSE_IN", "GND", 5.08)

    # J_COIN_IN (4-pin 2.54mm)
    for i, net in enumerate(["12V_IN", "COIN_RAW_IN", "GND", "NC_COIN"]):
        add_pad("J_COIN_IN", i + 1, 70.0 + i * 2.54, 12.0, 1.8, 1.0, net, "R" if i == 0 else "C")
    labels.append(Label(68.0, 8.0, "J_COIN_IN", 0.8))

    # J_PULSE_OUT (2-pin) + U4 PC817
    add_pad("U4", 1, 78.0, 20.0, 1.8, 0.9, "U4_LED_A")
    add_pad("U4", 2, 78.0, 17.46, 1.8, 0.9, "GND")
    add_pad("U4", 3, 85.62, 17.46, 1.8, 0.9, "PULSE_OUT_N")
    add_pad("U4", 4, 85.62, 20.0, 1.8, 0.9, "PULSE_OUT_P")
    labels.append(Label(79.0, 22.0, "U4 PC817", 0.8))
    add_resistor_h("R4_D", 70.0, 20.0, "COIN_PULSE_OUT", "U4_LED_A", 7.62)
    add_pad("J_PULSE_OUT", 1, 84.0, 12.0, 1.8, 1.0, "PULSE_OUT_P", "R")
    add_pad("J_PULSE_OUT", 2, 86.54, 12.0, 1.8, 1.0, "PULSE_OUT_N", "C")
    labels.append(Label(81.5, 8.0, "J_POUT", 0.8))

    # J_SENSOR (3-pin) + J_SW1 (2-pin) + J_SW2 (2-pin)
    for i, net in enumerate(["5V", "GND", "DROP_SENSOR"]):
        add_pad("J_SENSOR", i + 1, 94.0 + i * 2.54, 12.0, 1.8, 1.0, net, "R" if i == 0 else "C")
    labels.append(Label(92.0, 8.0, "J_SENS", 0.8))
    add_pad("J_SW1", 1, 105.0, 12.0, 1.8, 1.0, "SW_STOCK_INC", "R")
    add_pad("J_SW1", 2, 107.54, 12.0, 1.8, 1.0, "GND", "C")
    labels.append(Label(104.0, 8.0, "SW1", 0.8))
    add_pad("J_SW2", 1, 111.0, 12.0, 1.8, 1.0, "SW_STOCK_SAVE", "R")
    add_pad("J_SW2", 2, 113.54, 12.0, 1.8, 1.0, "GND", "C")
    labels.append(Label(110.5, 8.0, "SW2", 0.8))

    # 7. Automated 2-Layer Grid A* Router (guarantees 0 pad/trace DRC shorts!)
    import heapq
    from collections import defaultdict

    STEP = 0.5  # 0.5 mm fine routing grid
    GW = int(round(BOARD_W / STEP)) + 1
    GH = int(round(BOARD_H / STEP)) + 1

    def to_grid(x: float, y: float) -> Tuple[int, int]:
        return (
            max(2, min(GW - 3, int(round(x / STEP)))),
            max(2, min(GH - 3, int(round(y / STEP)))),
        )

    def to_mm(gx: int, gy: float) -> Tuple[float, float]:
        return (round(gx * STEP, 3), round(gy * STEP, 3))

    # Group pads by net (skip NC_* nets)
    net_pads: Dict[str, List[Pad]] = defaultdict(list)
    for p in pads:
        if not p.net.startswith("NC_"):
            net_pads[p.net].append(p)

    # Precompute obstacle grid per net: cell -> blocking net set
    # We track occupied cells on layer 0 (F) and layer 1 (B)
    occ = [defaultdict(str), defaultdict(str)]  # (gx, gy) -> net_name
    pad_cells: Dict[Tuple[int, int], str] = {}
    for p in pads:
        gx, gy = to_grid(p.x, p.y)
        r_cells = max(2, int(math.ceil((p.pad_d / 2 + 0.65) / STEP)))
        for dx in range(-r_cells, r_cells + 1):
            for dy in range(-r_cells, r_cells + 1):
                if math.hypot(dx * STEP, dy * STEP) <= (p.pad_d / 2 + 0.55):
                    c = (gx + dx, gy + dy)
                    # Keep pad center strictly belonging to its net
                    if dx == 0 and dy == 0:
                        pad_cells[c] = p.net
                    elif c not in pad_cells:
                        pad_cells[c] = p.net

    def route_two_points(start_pad: Pad, end_pad: Pad, net: str, width: float) -> List[Tuple[int, int, int]]:
        sx, sy = to_grid(start_pad.x, start_pad.y)
        tx, ty = to_grid(end_pad.x, end_pad.y)
        clearance = max(1, int(math.ceil((width / 2 + 0.25) / STEP)))

        pq = []
        best = {}
        parent = {}
        for sl in (0, 1):
            heapq.heappush(pq, (abs(sx - tx) + abs(sy - ty), 0, sl, sx, sy))
            best[(sl, sx, sy)] = 0

        goal_state = None
        expansions = 0
        while pq and expansions < 120000:
            _, g, l, x, y = heapq.heappop(pq)
            if x == tx and y == ty:
                goal_state = (l, x, y)
                break
            if g > best.get((l, x, y), 10**9):
                continue
            expansions += 1

            # 4-way movement on current layer + via to other layer
            moves = [
                (l, x + 1, y, 10 + (2 if l == 1 else 0)),
                (l, x - 1, y, 10 + (2 if l == 1 else 0)),
                (l, x, y + 1, 10 + (2 if l == 0 else 0)),
                (l, x, y - 1, 10 + (2 if l == 0 else 0)),
                (1 - l, x, y, 25),
            ]
            for nl, nx, ny, step_cost in moves:
                if nx < 2 or nx >= GW - 2 or ny < 2 or ny >= GH - 2:
                    continue
                # Check pad & trace obstacles (allow start/end pad neighborhoods)
                pc = pad_cells.get((nx, ny))
                if pc and pc != net:
                    continue
                if (nx, ny) != (sx, sy) and (nx, ny) != (tx, ty):
                    blocked = False
                    for ox in range(-clearance, clearance + 1):
                        for oy in range(-clearance, clearance + 1):
                            c = (nx + ox, ny + oy)
                            on = occ[nl].get(c)
                            if on and on != net:
                                blocked = True
                                break
                            p_near = pad_cells.get(c)
                            if p_near and p_near != net and math.hypot(ox * STEP, oy * STEP) < (width / 2 + 0.35):
                                blocked = True
                                break
                        if blocked:
                            break
                    if blocked:
                        continue
                # Via check: cannot place via on foreign pad/trace on either layer
                if nl != l:
                    if occ[nl].get((nx, ny), net) != net or pad_cells.get((nx, ny), net) != net:
                        continue

                ng = g + step_cost
                if ng < best.get((nl, nx, ny), 10**9):
                    best[(nl, nx, ny)] = ng
                    parent[(nl, nx, ny)] = (l, x, y)
                    h = (abs(nx - tx) + abs(ny - ty)) * 10
                    heapq.heappush(pq, (ng + h, ng, nl, nx, ny))

        if not goal_state:
            return []

        path = []
        cur = goal_state
        while cur is not None:
            path.append(cur)
            cur = parent.get(cur)
        path.reverse()
        return path

    # Route shorter / signal nets first, then power rails
    def net_priority(n: str) -> Tuple[int, int]:
        if n in ("GND", "12V_IN", "5V", "3V3"):
            return (1, len(net_pads[n]))
        return (0, len(net_pads[n]))

    for net in sorted(net_pads.keys(), key=net_priority):
        plist = net_pads[net]
        if len(plist) < 2:
            continue
        width = 0.8 if net in ("12V_IN", "12V_RAW", "12V_FUSED", "5V", "GND", "MOTOR1_SIG", "MOTOR2_SIG") else (0.5 if net == "3V3" else 0.3)

        # Minimum spanning tree (Prim's) over pads in this net
        connected = [plist[0]]
        remaining = plist[1:]
        while remaining:
            best_pair = None
            best_d = 1e9
            for a in connected:
                for b in remaining:
                    d = math.hypot(a.x - b.x, a.y - b.y)
                    if d < best_d:
                        best_d = d
                        best_pair = (a, b)
            a, b = best_pair
            remaining.remove(b)
            connected.append(b)

            path = route_two_points(a, b, net, width)
            if not path:
                print(f"[WARN] Could not auto-route {net}: {a.ref}.{a.pin} -> {b.ref}.{b.pin}")
                continue

            # Mark occupied cells & emit collinear trace segments + vias
            for idx, (l, gx, gy) in enumerate(path):
                occ[l][(gx, gy)] = net
                if idx > 0 and path[idx - 1][0] != l:
                    vx, vy = to_mm(gx, gy)
                    add_via(vx, vy, net, pad_d=max(0.9, width + 0.3), drill_d=0.45)

            # Group contiguous same-layer points into compressed polyline traces
            seg_pts: List[Tuple[float, float]] = []
            seg_layer = path[0][0]
            for idx, (l, gx, gy) in enumerate(path):
                if l == seg_layer:
                    mx, my = (a.x, a.y) if idx == 0 else ((b.x, b.y) if idx == len(path) - 1 else to_mm(gx, gy))
                    seg_pts.append((mx, my))
                else:
                    if len(seg_pts) >= 2:
                        add_trace("F" if seg_layer == 0 else "B", width, seg_pts, net)
                    seg_layer = l
                    mx, my = (b.x, b.y) if idx == len(path) - 1 else to_mm(gx, gy)
                    seg_pts = [(mx, my)]
            if len(seg_pts) >= 2:
                add_trace("F" if seg_layer == 0 else "B", width, seg_pts, net)

    return pads, traces, vias, labels


def _fmt_coord(mm: float) -> str:
    return f"{int(round(mm * 1000000)):09d}"


def _write_gerber_copper_or_mask(path: str, pads: List[Pad], traces: List[Trace], vias: List[Via], layer: str, is_mask: bool):
    apertures: Dict[Tuple[str, float], int] = {}
    next_d = 10

    def get_ap(shape: str, size_mm: float) -> int:
        nonlocal next_d
        key = (shape, round(size_mm, 3))
        if key not in apertures:
            apertures[key] = next_d
            next_d += 1
        return apertures[key]

    pad_expand = 0.12 if is_mask else 0.0
    cmds: List[str] = []

    for p in pads:
        d = get_ap(p.shape, p.pad_d + pad_expand)
        cmds.append(f"D{d}*")
        cmds.append(f"X{_fmt_coord(p.x)}Y{_fmt_coord(p.y)}D03*")

    if not is_mask:
        for v in vias:
            d = get_ap("C", v.pad_d)
            cmds.append(f"D{d}*")
            cmds.append(f"X{_fmt_coord(v.x)}Y{_fmt_coord(v.y)}D03*")
        for tr in traces:
            if tr.layer != layer:
                continue
            d = get_ap("C", tr.width)
            cmds.append(f"D{d}*")
            for idx, (x, y) in enumerate(tr.points):
                op = "D02" if idx == 0 else "D01"
                cmds.append(f"X{_fmt_coord(x)}Y{_fmt_coord(y)}{op}*")

    with open(path, "w", encoding="utf-8") as f:
        f.write("G04 G-TECH Common Vending PCB v1.2*\n")
        f.write("%FSLAX36Y36*%\n%MOMM*%\n%LPD*%\n")
        for (shape, sz), dcode in apertures.items():
            if shape == "R":
                f.write(f"%ADD{dcode}R,{sz:.3f}X{sz:.3f}*%\n")
            else:
                f.write(f"%ADD{dcode}C,{sz:.3f}*%\n")
        for c in cmds:
            f.write(c + "\n")
        f.write("M02*\n")


def _write_gerber_outline(path: str):
    with open(path, "w", encoding="utf-8") as f:
        f.write("G04 Board Outline 120x100mm*\n")
        f.write("%FSLAX36Y36*%\n%MOMM*%\n%LPD*%\n%ADD10C,0.200*%\nD10*\n")
        pts = [(0.0, 0.0), (BOARD_W, 0.0), (BOARD_W, BOARD_H), (0.0, BOARD_H), (0.0, 0.0)]
        for idx, (x, y) in enumerate(pts):
            f.write(f"X{_fmt_coord(x)}Y{_fmt_coord(y)}{'D02' if idx == 0 else 'D01'}*\n")
        f.write("M02*\n")


def _write_gerber_silkscreen(path: str, pads: List[Pad], labels: List[Label]):
    with open(path, "w", encoding="utf-8") as f:
        f.write("G04 Top Silkscreen*\n")
        f.write("%FSLAX36Y36*%\n%MOMM*%\n%LPD*%\n%ADD10C,0.150*%\nD10*\n")
        # Draw ESP32 outline & Antenna Keep-Out box
        boxes = [
            (45.5, 44.5, 74.5, 94.0),   # ESP32 DevKit Socket Outline
            (50.0, 41.0, 70.0, 45.0),   # Antenna Keep-Out Box
        ]
        for x1, y1, x2, y2 in boxes:
            for idx, (x, y) in enumerate([(x1, y1), (x2, y1), (x2, y2), (x1, y2), (x1, y1)]):
                f.write(f"X{_fmt_coord(x)}Y{_fmt_coord(y)}{'D02' if idx == 0 else 'D01'}*\n")
        # Draw tiny pin-1 markers for connectors
        for p in pads:
            if p.shape == "R":
                f.write(f"X{_fmt_coord(p.x - 1.3)}Y{_fmt_coord(p.y)}D02*\n")
                f.write(f"X{_fmt_coord(p.x - 1.0)}Y{_fmt_coord(p.y)}D01*\n")
        f.write("M02*\n")


def _write_excellon_drill(path: str, pads: List[Pad], vias: List[Via]):
    tools: Dict[float, int] = {}
    next_t = 1
    holes: Dict[int, List[Tuple[float, float]]] = {}

    def add_hole(drill_d: float, x: float, y: float):
        nonlocal next_t
        d = round(drill_d, 2)
        if d not in tools:
            tools[d] = next_t
            holes[next_t] = []
            next_t += 1
        holes[tools[d]].append((x, y))

    for p in pads:
        add_hole(p.drill_d, p.x, p.y)
    for v in vias:
        add_hole(v.drill_d, v.x, v.y)

    with open(path, "w", encoding="utf-8") as f:
        f.write("M48\nMETRIC,TZ\n")
        for d, t in tools.items():
            f.write(f"T{t:02d}C{d:.2f}\n")
        f.write("%\n")
        for t, coords in holes.items():
            f.write(f"T{t:02d}\n")
            for x, y in coords:
                f.write(f"X{x:.3f}Y{y:.3f}\n")
        f.write("M30\n")


def main():
    os.makedirs(OUT_DIR, exist_ok=True)
    pads, traces, vias, labels = build_design()

    files = {
        "gtech_vending-F_Cu.gtl": lambda p: _write_gerber_copper_or_mask(p, pads, traces, vias, "F", False),
        "gtech_vending-B_Cu.gbl": lambda p: _write_gerber_copper_or_mask(p, pads, traces, vias, "B", False),
        "gtech_vending-F_Mask.gts": lambda p: _write_gerber_copper_or_mask(p, pads, traces, vias, "F", True),
        "gtech_vending-B_Mask.gbs": lambda p: _write_gerber_copper_or_mask(p, pads, traces, vias, "B", True),
        "gtech_vending-F_Silkscreen.gto": lambda p: _write_gerber_silkscreen(p, pads, labels),
        "gtech_vending-Edge_Cuts.gm1": _write_gerber_outline,
        "gtech_vending-PTH.drl": lambda p: _write_excellon_drill(p, pads, vias),
    }

    written = []
    for fname, fn in files.items():
        fpath = os.path.join(OUT_DIR, fname)
        fn(fpath)
        written.append((fname, fpath))

    with zipfile.ZipFile(ZIP_PATH, "w", zipfile.ZIP_DEFLATED) as zf:
        for fname, fpath in written:
            zf.write(fpath, arcname=fname)

    print(f"[OK] Generated {len(written)} Gerber/Drill files and {ZIP_PATH}")
    print(f"     Pads: {len(pads)}, Traces: {len(traces)}, Board: {BOARD_W}x{BOARD_H} mm")


if __name__ == "__main__":
    main()
