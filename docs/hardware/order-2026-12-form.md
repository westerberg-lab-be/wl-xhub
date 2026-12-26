# The text for PCBWay's order form

Ready to copy, one block for each of the three order lines. **Nothing has been sent.** The files to upload, with their marks, and the form's
settings are in [order-2026-12.md](order-2026-12.md); the source of each note is `hardware/<board>/fab/README.md`.

## 1. Hub

```text
Main board, 258 x 115 mm, 6 layers, FR-4, 1.55 mm (+-10 %) finished.
5 boards, 1 of them assembled. Please confirm that assembling 1 of 5 is accepted.
Turnkey assembly, top side: you buy and solder every part on the parts list.
Immersion gold, 1 oz copper outside and inside, tented vias. No special via option. No controlled impedance.
Least track and space 0.15 mm, least hole 0.2 mm.

STACK-UP. Your standard six-layer build: top / 2116 prepreg 0.1195 mm / layer 2 / core 0.43 mm / layer 3 / 7628 prepreg 0.175 mm /
layer 4 / core 0.43 mm / layer 5 / 2116 prepreg 0.1195 mm / bottom.

RAILS. Breakaway rails on the left and right edges only. Connectors overhang the front edge by up to 21 mm, and others stand at the rear
edge; no rail or panel neighbor there.

ASSEMBLY.
- C707, C708, C709, C720, C721 and C722 are bipolar electrolytics, marked BP on the drawing: no polarity.
- R812 and R817 are drawn but not fitted, and are on no list.
- Pin 1 or the cathode of every directional part is on the assembly drawing. Please send photographs of D103, D104 and D105 before reflow.
- The five BNC sockets J801 to J805 are Amphenol RF 31-5431, not 031-5431-10RFX: that one does not fit our front panel.
- Pack the loose nuts and washers of the five BNC sockets (31-5431) with the boards.
- The RP2354A (order code SC1511-A4) stays blank. No programming and no function test.

PARTS. You may buy a part from any authorized distributor of its maker, not only from the one you use first.
A line marked "Substitutes: Yes" may be replaced by a part with the same description.
A line marked "Substitutes: No" is protected: do not replace it, not even with a similar part number, before we have agreed in writing.
Before payment, please tell us for each protected part whether you have a source, and the delivery time. Tell us about each one you cannot get.
```

## 2. `amb`

```text
Ambient sensor board, revision B, 34 x 50 mm, 2 layers, FR-4, 1.6 mm finished.
5 boards, 1 of them assembled. Please confirm that assembling 1 of 5 is accepted.
Turnkey assembly, top side: you buy and solder every part on the parts list.
Immersion gold, 1 oz copper, tented vias. No special via option. Least track and space 0.15 mm, least hole 0.3 mm.

PANEL. Please make the panel: at least 50 x 50 mm, break-away rails along the panel's two longer edges, three fiducials on the rails.
Sockets open at the board's long edges and the RJ45 at one short edge: place no tab at a socket's mouth. Send us the panel drawing before
making it.

ASSEMBLY.
- U103 (OPT4001) is a light sensor that looks up through its clear package: no coating, label or flux residue on it.
- U104 and U105 (TLA2024) have no visible leads: please send an X-ray, or a photograph from the side.
- R121 and R122 are drawn but not fitted, and are on no list.

PARTS. You may buy a part from any authorized distributor of its maker, not only from the one you use first.
A line marked "Substitutes: Yes" may be replaced by a part with the same description.
A line marked "Substitutes: No" is protected: do not replace it, not even with a similar part number, before we have agreed in writing.
Before payment, please tell us for each protected part whether you have a source, and the delivery time. Tell us about each one you cannot get.
```

## 3. `air`

```text
Air sensor board, 12 x 26 mm, 2 layers, FR-4, 1.6 mm finished.
5 boards, 1 of them assembled. Please confirm that assembling 1 of 5 is accepted.
Turnkey assembly, top side: you buy and solder every part on the parts list.
Immersion gold, 1 oz copper, tented vias. No special via option. Least track and space 0.15 mm, least hole 0.3 mm.

PANEL. Please make the panel: at least 50 x 50 mm, break-away rails along the panel's two longer edges, three fiducials on the rails: the
board has none of its own. Place no tab at the sensor's end or at the socket's mouth. Send us the panel drawing before making it.

ASSEMBLY. U101 (HDC3120) has an open humidity sensor in its top.
- No-clean solder paste only. Do not wash this board, no ultrasonic cleaning, no conformal coating, nothing on the sensor's opening.
- One reflow. Pack in a metallic anti-static bag, not polyethylene.
- Pick-up nozzle: inside diameter 0.915 to 1.875 mm, so that it does not touch the sensor.

PARTS. You may buy a part from any authorized distributor of its maker, not only from the one you use first.
A line marked "Substitutes: Yes" may be replaced by a part with the same description.
A line marked "Substitutes: No" is protected: do not replace it, not even with a similar part number, before we have agreed in writing.
Before payment, please tell us for each protected part whether you have a source, and the delivery time. Tell us about each one you cannot get.
```

## 4. The protected parts

To paste where PCBWay asks which parts must not change. Maker, part number, board: 63 parts, the lines marked "No" in the three parts lists
(`tests/test_fab.py` holds the two together).

```text
Abracon | ABM8-272-T3 | hub
Abracon | AOTA-B201610S3R3-101-T | hub
Adam Tech | BHR-12-VUA | hub
Amphenol ICC | RJHSE5380 | hub, amb
Amphenol RF | 31-5431 | hub
Bourns | SRP3212A-2R2M | hub
Broadcom | AFBR-1624Z | hub
Broadcom | AFBR-2624Z | hub
Broadcom | HFBR-1414TZ | hub
C&K | KMR211NG LFS | hub
Diodes Incorporated | 1N4148W-7-F | hub
Diodes Incorporated | BAT54S-7-F | hub
Diodes Incorporated | DFLS140-7 | hub
GCT | USB4105-GF-A | hub
Infineon Technologies | IRLML0030TRPBF | hub
JST | B4B-XH-A | hub
JST | BM09B-GHS-TBT | hub
JST | SM02B-GHS-TB | amb
JST | SM03B-GHS-TB | amb
JST | SM03B-SRSS-TB | hub
JST | SM04B-GHS-TB | amb, air
JST | SM04B-SRSS-TB | amb
Kingbright | APT1608EC | hub
Microchip Technology | MCP4728-E/UN | hub
Murata Electronics | GCM31CR71E475KA55K | hub
Murata Electronics | GCM32ER71A226KE12L | hub
Murata Electronics | GRM31CR71E106KA12L | hub
Murata Electronics | LQM21PN1R0MC0D | hub
Murata Electronics | ZRB15XR61A475ME01D | hub
Neutrik | NC3FAAH2 | hub
Nidec Components | CHS-01TB | hub
NXP Semiconductors | PCA9615DPZ | hub, amb
onsemi | MBR0520LT1G | hub
Panasonic Electronic Components | ECE-A1AN471U | hub
Panasonic Electronic Components | EEU-FR1E471 | hub
Panasonic Electronic Components | ERA-3AEB1022V | hub
Panasonic Electronic Components | ERA-3AEB1472V | hub
Panasonic Electronic Components | ERA-3AEB151V | hub
Panasonic Electronic Components | ERA-3AEB4992V | hub
Raspberry Pi | RP2354A | hub
STMicroelectronics | USBLC6-2SC6 | hub, amb
Susumu | HRG3216P-3400-B-T1 | hub
TDK Electronics | B82462G4472M000 | hub
Texas Instruments | ADS8588SIPMR | hub
Texas Instruments | ESD2CAN24DBZRQ1 | hub, amb
Texas Instruments | HDC3120DEFR | air
Texas Instruments | INA181A1IDBVR | hub
Texas Instruments | LM74700QDBVRQ1 | hub
Texas Instruments | OPA2197IDR | hub
Texas Instruments | OPT4001DTSR | amb
Texas Instruments | TLA2024IRUGR | amb
Texas Instruments | TLV3502AIDCNR | hub
Texas Instruments | TLV9024PWR | hub
Texas Instruments | TPS2553DBVR | hub
Texas Instruments | TPS62913RPUR | hub
Texas Instruments | TPS65131RGER | hub
Texas Instruments | TPS7A2033PDBVR | hub, amb
Texas Instruments | TPS7A3001DGNR | hub
Texas Instruments | TPS7A4901DGNR | hub
THAT Corporation | 1512S08-U | hub
Vishay General Semiconductor | 1N4004GP-E3/54 | hub
Vishay General Semiconductor | SMBJ12A-E3/52 | hub
Wurth Elektronik | 865250543005 | hub
```
