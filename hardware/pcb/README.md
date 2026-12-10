# G-TECH Common Vending Machine PCB (QR + Coin + Stock + RFID)

Unified 2-layer controller motherboard compatible with **both**:
- [esp32_vending_qr_coin_stock_node.ino](../../firmware/arduino/esp32_vending_qr_coin_stock_node/esp32_vending_qr_coin_stock_node.ino) (Razorpay QR + Coin Acceptor + Stock + Drop Sensor)
- [esp32_rfid_vending_node.ino](../../firmware/arduino/esp32_rfid_vending_node/esp32_rfid_vending_node.ino) (MFRC522 RFID Tap + Motor Relay + Buzzer)

---

## 1. Plug-and-Replace ESP32 Socket (Zero-Solder Field Replacement)

Instead of soldering the ESP32 directly onto the PCB, this board uses **two 19-pin 2.54 mm Female Header Sockets** (`J_ESP_L` and `J_ESP_R`, spaced **25.4 mm / 1.00 inch** apart for standard 38-pin **ESP32-WROOM-32 DevKitC / NodeMCU-32S**).

- **If an ESP32 fails in the field:**
  1. Power OFF the 12V DC supply.
  2. Pull the faulty ESP32 straight up out of `J_ESP_L` / `J_ESP_R`.
  3. Plug in a spare ESP32 DevKit (**USB port facing OUTWARD toward the top board edge** so a USB cable can be plugged in easily, aligning `3V3` / `GND` / `EN` silkscreen labels).
  4. Power ON—Zero-Touch Discovery will register the new MAC in the cloud portal.

---

## 2. Files Included

| File | Purpose |
| :--- | :--- |
| [BOM_JLCPCB.csv](./BOM_JLCPCB.csv) | Complete Bill of Materials with footprints and part notes for JLCPCB / local sourcing |
| [NETLIST.csv](./NETLIST.csv) | Exact pin-to-pin netlist for EasyEDA / KiCad schematic capture & verification |
| [gtech_common_vending_pcb.kicad_sch](./gtech_common_vending_pcb.kicad_sch) | KiCad 7/8 schematic ready to open, assign PCB footprints, and route |

> **100% Through-Hole (THT) & Serviceable:** All resistors (`1/4W` axial), capacitors (`100nF` disc & `470uF` radial), regulators (`LM2596T-5.0` TO-220-5 & `LD1117V33` TO-220-3), diodes (`1N4007`/`1N5822`), transistors (`2N2222A` TO-92), and optocouplers (`PC817` DIP-4) are **Through-Hole (THT)** for easy hand soldering and field repair. `J_TFT` (9-pin) and `J_RFID` (8-pin) use **2.54 mm RMC (Relimate / Molex KK) locking connectors**, and `J_MOTOR1` / `J_MOTOR2` use **3-pin (`+12V`, `-12V/GND`, `SIGNAL`)** headers/terminals.

---

## 3. Unified GPIO Assignment

| ESP32 Pin | Net Name | QR + Coin Mode | RFID Mode |
| :--- | :--- | :--- | :--- |
| **GPIO 18** | `SPI_SCK` | TFT SCK | TFT SCK + MFRC522 SCK |
| **GPIO 23** | `SPI_MOSI` | TFT MOSI | TFT MOSI + MFRC522 MOSI |
| **GPIO 19** | `SPI_MISO` | *(NC)* | MFRC522 MISO (TFT SDO left NC) |
| **GPIO 5** | `TFT_CS` | ILI9488 CS | ILI9488 CS |
| **GPIO 2** | `TFT_DC` | ILI9488 DC/RS | ILI9488 DC/RS |
| **GPIO 4** | `TFT_RST` | ILI9488 RESET | ILI9488 RESET |
| **GPIO 15** | `RFID_SS` | *(NC)* | MFRC522 SDA / SS |
| **GPIO 22** | `RFID_RST` | *(NC)* | MFRC522 RST |
| **GPIO 26** | `MOTOR1_CTRL` | Motor 1 Relay (`IN1`) | Motor 1 Relay (`IN1`) |
| **GPIO 27** | `AUX27_CTRL` | Motor 2 Relay (`IN2`) | Piezo Buzzer (`J_AUX27` jumper) |
| **GPIO 25** | `COIN_PULSE_OUT` | Mirrored Coin Out (PC817) | *(NC)* |
| **GPIO 13** | `COIN_PULSE_IN` | Coin Acceptor In (PC817 + RC filter) | *(NC)* |
| **GPIO 14** | `DROP_SENSOR` | IR Drop Sensor (10k + 100nF) | *(Optional)* |
| **GPIO 32** | `SW_STOCK_INC` | Stock +1 Switch (10k + 100nF) | *(Optional)* |
| **GPIO 33** | `SW_STOCK_SAVE` | Stock Save/Mode Switch (10k + 100nF) | *(Optional)* |

---

## 4. PCB Layout & Manufacturing Checklist (2-Layer, 1.6 mm FR4, 1 oz Cu)

1. **Trace Widths:**
   - `12V_IN`, `12V_RAW`, `5V`, `MOTOR_LOAD`, `GND_PWR`: **1.5 mm – 2.0 mm** (or copper pour).
   - `3V3`: **0.6 mm – 0.8 mm**.
   - SPI & GPIO signals: **0.25 mm – 0.30 mm**.
2. **Ground Separation (Star Ground):**
   - Keep `GND_PWR` (12V input, relays, motor load) separate from `GND` (ESP32, TFT, RFID), joining at a single wide trace next to `C1` (470 µF input cap).
3. **Anti-EMI & Anti-Brownout:**
   - Place `C3` (470 µF) + `C4` (100 nF) directly next to `J_ESP_L` `3V3`/`GND` pins.
   - Place `D2` / `D3` (1N4007) directly across relay coils and motor terminals.
   - Keep `U3` (PC817 optocoupler) between the 12V `J_COIN_IN` header and `GPIO 13` so 12V spikes cannot reach the ESP32.
4. **ESP32 USB Access & Antenna Keep-Out:**
   - Orient `J_ESP_L` / `J_ESP_R` so the **ESP32 USB port faces OUTWARD flush with the top edge of the PCB** for unobstructed USB cable insertion.
   - Keep a **copper/ground-pour keep-out zone** (no copper on top or bottom layers) directly underneath the ESP32's Wi-Fi PCB antenna end.
