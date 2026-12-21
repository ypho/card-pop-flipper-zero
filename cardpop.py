#!/usr/bin/env python3
"""
cardpop.py - Pokemon Trading Card Game (Game Boy Color, English) "Card Pop!" toolkit for the Flipper Zero.

STEP 1  Copy CardPop_Discovery.ir to the Flipper (SD card: infrared/).
        Run CARD_00 .. CARD_09 against the GBC (it sits on the Card Pop screen).
        Write down which card each signal gave. Failed pops give no card: just skip them.

STEP 2  Tell this script what you got. The game picks the card from a hash of your own save's
        player name (that includes 2 hidden random bytes, so the typed name alone is not enough);
        a handful of results is enough to recover that hash. Example:

            python3 cardpop.py --player=YPHO --card0=Farfetchd --card1="Pokemon Flute" --card2=Vaporeon \\
                               --card3=Diglett --card4=Tentacool --card5=Squirtle

        or just run `python3 cardpop.py` and answer the questions (Enter skips a question).

STEP 3  The script writes one .ir file per rarity (circle / diamond / star) with a signal for every
        card your save can receive.  Copy them to the Flipper and pick the card you want.

Options
  --player=NAME        your in-game name; only used for the output file names
  --card0 .. --card9   the card you got from CARD_00 .. CARD_09 (name as printed on the card)
  --sum=N --xor=N      if you already know the hash (printed by an earlier run), skip the discovery
  --outdir=DIR         where to write the files (default: current directory)
  --discovery          (re)write the discovery file only
  --list-cards         print every obtainable card by rarity

Derived from the pret/poketcg disassembly of the English version. Unverified on other regions.
"""
import bisect
import difflib
import os
import re
import sys

MC_US = 4 / 4.194304           # microseconds per M-cycle at normal speed
ADDR_NAME = 0xC500
ADDR_SEARCH_RESULT = 0xC5F3
ADDR_ERROR_CODE = 0xC5EA
NAME_LEN = 16
CMD_CLOSE, CMD_RECEIVE = 0, 3

# ---------------------------------------------------------------- transmit model

def bit_slot(t, one):
    """Time after TransmitIRBit (call already counted). Returns (t, pulse or None)."""
    if one:
        return t + 93, None
    t += 2                      # jr c not taken
    t += 3
    rise = t                    # ld [hl], RP_WRITE_HIGH
    t += 24                     # ld a,5 / jr / delay loop
    t += 3
    fall = t                    # ld [hl], RP_WRITE_LOW
    t += 64                     # ld a,14 / jr / delay loop / ret
    return t, (rise, fall)


def emit_byte_gbc(t, b, pulses):
    """Model of the game's own TransmitByteThroughIR entered at time t. Returns end time."""
    t += 16                                     # prologue
    t += 1 + 6
    t, _ = bit_slot(t, True)                    # idle slot
    t += 1 + 6
    t, p = bit_slot(t, False)                   # start pulse
    pulses.append(p)
    t += 4                                      # ld c,8 x2
    for i in range(8):
        bit = (b >> i) & 1
        t += 2 + 2 + 6                          # ld a,0 / rr b / call
        t, p = bit_slot(t, bit == 1)
        if p:
            pulses.append(p)
        t += 4 if i < 7 else 3                  # dec c / jr nz
    t += 21                                     # epilogue
    return t


START_ONSET = 128                               # entry -> start pulse rise

# ---- centred sender: put every pulse in the middle of the receiver's sampling window
CENTERED = False
PULSE_W = 32            # pulse width in M-cycles (~30 us) for the centred sender
BYTE_LEN_CENTERED = 1130  # onset-to-onset spacing between bytes (M-cycles)


def receiver_window_samples():
    """Sample instants (M-cycles, relative to the poll sample that first sees light)
    of each of the 8 bit windows in ReceiveByteThroughIR."""
    t = -3 + 6 + 2 + 59 + 2
    wins = []
    for _ in range(8):
        t += 2 + 8
        samples = [t + 3]
        t += 6
        for it in range(9):
            samples.append(t + 3)
            t += 6
            t += 4 if it < 8 else 3
        t += 7
        wins.append(samples)
    return wins


_WINS = receiver_window_samples()
# poll samples are 9 M-cycles apart, so the detecting sample lands 0..8 after the pulse onset
_PULSE_START = [((w[0] + w[-1]) / 2 + 4.0) - PULSE_W / 2 for w in _WINS]


def emit_byte_centered(t, b, pulses):
    onset = t + START_ONSET
    pulses.append((onset, onset + PULSE_W))
    for i in range(8):
        if not (b >> i) & 1:
            p = onset + _PULSE_START[i]
            pulses.append((p, p + PULSE_W))
    return t + BYTE_LEN_CENTERED


def emit_byte(t, b, pulses):
    return (emit_byte_centered if CENTERED else emit_byte_gbc)(t, b, pulses)
BYTE_GAP = 18                                   # caller overhead between bytes (game timing only)
HANDSHAKE_TO_PACKET_US = 3100                   # $AA onset -> next byte onset


def checksum(data):
    return (-sum(data)) & 0xFF


def write_stream(dest, data, filler=0):
    """Byte list for: packet + data + data checksum.
    filler is used for register bytes the game ignores (0xFF = fewest IR pulses)."""
    buf = [filler, CMD_RECEIVE, filler, filler, dest & 0xFF, dest >> 8, len(data), filler]
    pkt = [0x49, 0x52] + buf + [checksum(buf)]
    return pkt + list(data) + [checksum(data)]


def close_stream(filler=0):
    buf = [filler, CMD_CLOSE] + [filler] * 6
    return [0x49, 0x52] + buf + [checksum(buf)]


def build_command(payload):
    """$AA handshake, long wait, then payload bytes back to back."""
    pulses = []
    t = 0
    emit_byte(t, 0xAA, pulses)
    t = int(HANDSHAKE_TO_PACKET_US / MC_US)
    for i, b in enumerate(payload):
        t = emit_byte(t, b, pulses)
        t += 0 if CENTERED else BYTE_GAP
    return pulses


def build_request(frames=3, period_us=5000):
    pulses = []
    for k in range(frames):
        emit_byte(int(k * period_us / MC_US), 0xAA, pulses)
    return pulses


def build_ack_train(frames=50, period_us=4700):
    pulses = []
    for k in range(frames):
        emit_byte(int(k * period_us / MC_US), 0x33, pulses)
    return pulses


def build_auto_steps(name_bytes, req_frames=2, ack_frames=30):
    f = 0xFF
    return [
        build_request(frames=req_frames, period_us=5000),
        build_command(write_stream(ADDR_NAME, name_bytes, f)),
        build_command(write_stream(ADDR_SEARCH_RESULT, [0], f)),
        build_command(write_stream(ADDR_ERROR_CODE, [0], f)),
        build_command(close_stream(f)),
        build_ack_train(frames=ack_frames),
    ], [None,
        write_stream(ADDR_NAME, name_bytes, f),
        write_stream(ADDR_SEARCH_RESULT, [0], f),
        write_stream(ADDR_ERROR_CODE, [0], f),
        close_stream(f), None]


def merge_steps(steps, gap_us):
    """Concatenate step pulse lists with gap_us of silence between them."""
    out, t = [], 0.0
    for p in steps:
        out += [(r + t, fl + t) for r, fl in p]
        t += max(fl for _, fl in p) + gap_us / MC_US
    return out


# ---------------------------------------------------------------- raw conversion

PULSE_EXTRA_US = 0     # lengthen every pulse by this many us (stronger signal for the GBC sensor)


def to_raw_us(pulses):
    """Pulses in M-cycles -> alternating mark/space durations in us (starts with mark)."""
    edges = []
    for rise, fall in sorted(pulses):
        edges.append((round(rise * MC_US), round(fall * MC_US) + PULSE_EXTRA_US))
    out = []
    for i, (r, f) in enumerate(edges):
        if i:
            out.append(max(1, r - edges[i - 1][1]))
        out.append(max(1, f - r))
    return out


def raw_to_pulses_mc(raw):
    pulses, t = [], 0.0
    for i in range(0, len(raw), 2):
        rise = t
        t += raw[i]
        pulses.append((rise / MC_US, t / MC_US))
        if i + 1 < len(raw):
            t += raw[i + 1]
    return pulses


# ---------------------------------------------------------------- receiver model (for self-check)

class Light:
    def __init__(self, pulses, offset=0.0):
        self.r = [p[0] + offset for p in pulses]
        self.f = [p[1] + offset for p in pulses]

    def __call__(self, t):
        i = bisect.bisect_right(self.r, t) - 1
        return i >= 0 and t < self.f[i]


def receive_byte(light, t, timeout=True):
    """Model of ReceiveByteThroughIR. Returns (byte or None, end time)."""
    t += 12 + 2 + 3
    for _ in range(256):
        sample = light(t + 3)
        if sample:
            t += 3 + 3
            break
        t += 3 + 2 + 1 + 3
    else:
        return None, t
    t += 2 + 59 + 2                                   # ld a,15 + loop + ld e,8
    d = 0
    for _ in range(8):
        t += 2 + 8
        a = 1
        if light(t + 3):
            a = 0
        t += 6
        for it in range(9):
            if light(t + 3):
                a = 0
            t += 6
            t += 4 if it < 8 else 3
        d = (d >> 1) | (0x80 if a else 0)
        t += 7
    return d, t


def decode_stream(pulses, count, start=-6000.0):
    light = Light(pulses)
    t, out = start, []
    while len(out) < count:
        b, t = receive_byte(light, t)
        if b is None:
            if t > (pulses[-1][1] + 20000):
                break
            continue
        out.append(b)
        t += 6
    return out


def simulate_responder_handshake(pulses, payload):
    """GBC in Func_1971e: wait $AA, answer $33 (modeled time), then read the packet."""
    light = Light(pulses)
    t = -6000.0
    while True:
        b, t = receive_byte(light, t)
        if b == 0xAA:
            break
        assert t < 50000, "never heard $AA"
    scratch = []
    t = emit_byte_gbc(t, 0x33, scratch)               # the GBC's ack transmission time
    out = []
    first = True
    while len(out) < len(payload):
        b, t = receive_byte(light, t)
        if b is None:
            return out, "timeout"
        out.append(b)
    return out, "ok"


CENTERED = True          # pulses centred in the receiver's sampling window (most reliable)
FREQ = 455000            # carrier of the raw signal (the plain pulses are what the GBC sees)
DUTY = 0.5
GAP_MS = 500             # pause between the steps of one signal
ACK_FRAMES = 30
VSTEP = 16               # discovery names: byte 0 = 0xFF - k*16

# ------------------------------------------------------------------ card table (from cards.asm)
# (id, name, rarity 0 circle / 1 diamond / 2 star / 255 promo, set, is_energy)
CARD_TABLE = [
    (1, 'Grass Energy', 0, 5, True),
    (2, 'Fire Energy', 0, 5, True),
    (3, 'Water Energy', 0, 5, True),
    (4, 'Lightning Energy', 0, 5, True),
    (5, 'Fighting Energy', 0, 5, True),
    (6, 'Psychic Energy', 0, 5, True),
    (7, 'Double Colorless Energy', 1, 5, True),
    (8, 'Bulbasaur', 0, 1, False),
    (9, 'Ivysaur', 1, 1, False),
    (10, 'Venusaur', 2, 4, False),
    (11, 'Venusaur', 2, 1, False),
    (12, 'Caterpie', 0, 1, False),
    (13, 'Metapod', 0, 1, False),
    (14, 'Butterfree', 1, 1, False),
    (15, 'Weedle', 0, 1, False),
    (16, 'Kakuna', 1, 1, False),
    (17, 'Beedrill', 2, 1, False),
    (18, 'Ekans', 0, 3, False),
    (19, 'Arbok', 1, 3, False),
    (20, 'Nidoran F', 0, 2, False),
    (21, 'Nidorina', 1, 2, False),
    (22, 'Nidoqueen', 2, 2, False),
    (23, 'Nidoran M', 0, 0, False),
    (24, 'Nidorino', 1, 0, False),
    (25, 'Nidoking', 2, 1, False),
    (26, 'Zubat', 0, 3, False),
    (27, 'Golbat', 1, 3, False),
    (28, 'Oddish', 0, 2, False),
    (29, 'Gloom', 1, 2, False),
    (30, 'Vileplume', 2, 2, False),
    (31, 'Paras', 0, 2, False),
    (32, 'Parasect', 1, 2, False),
    (33, 'Venonat', 0, 3, False),
    (34, 'Venomoth', 2, 3, False),
    (35, 'Bellsprout', 0, 1, False),
    (36, 'Weepinbell', 1, 1, False),
    (37, 'Victreebel', 2, 1, False),
    (38, 'Grimer', 0, 3, False),
    (39, 'Muk', 2, 3, False),
    (40, 'Exeggcute', 0, 2, False),
    (41, 'Exeggutor', 1, 2, False),
    (42, 'Koffing', 0, 3, False),
    (43, 'Weezing', 1, 3, False),
    (44, 'Tangela', 0, 3, False),
    (45, 'Tangela', 0, 0, False),
    (46, 'Scyther', 2, 0, False),
    (47, 'Pinsir', 2, 0, False),
    (48, 'Charmander', 0, 0, False),
    (49, 'Charmeleon', 1, 0, False),
    (50, 'Charizard', 2, 1, False),
    (51, 'Vulpix', 0, 2, False),
    (52, 'Ninetales', 2, 2, False),
    (53, 'Ninetales', 2, 3, False),
    (54, 'Growlithe', 1, 0, False),
    (55, 'Arcanine', 255, 4, False),
    (56, 'Arcanine', 1, 0, False),
    (57, 'Ponyta', 0, 0, False),
    (58, 'Rapidash', 1, 1, False),
    (59, 'Magmar', 1, 0, False),
    (60, 'Magmar', 1, 3, False),
    (61, 'Flareon', 1, 2, False),
    (62, 'Flareon', 2, 1, False),
    (63, 'Moltres', 2, 2, False),
    (64, 'Moltres', 2, 4, False),
    (65, 'Squirtle', 0, 1, False),
    (66, 'Wartortle', 1, 1, False),
    (67, 'Blastoise', 2, 1, False),
    (68, 'Psyduck', 0, 3, False),
    (69, 'Golduck', 1, 3, False),
    (70, 'Poliwag', 0, 3, False),
    (71, 'Poliwhirl', 1, 3, False),
    (72, 'Poliwrath', 2, 3, False),
    (73, 'Tentacool', 0, 3, False),
    (74, 'Tentacruel', 1, 3, False),
    (75, 'Seel', 1, 0, False),
    (76, 'Dewgong', 1, 0, False),
    (77, 'Shellder', 0, 2, False),
    (78, 'Cloyster', 1, 2, False),
    (79, 'Krabby', 0, 1, False),
    (80, 'Kingler', 1, 1, False),
    (81, 'Horsea', 0, 3, False),
    (82, 'Seadra', 1, 3, False),
    (83, 'Goldeen', 0, 0, False),
    (84, 'Seaking', 1, 0, False),
    (85, 'Staryu', 0, 0, False),
    (86, 'Starmie', 0, 1, False),
    (87, 'Magikarp', 1, 0, False),
    (88, 'Gyarados', 2, 0, False),
    (89, 'Lapras', 2, 2, False),
    (90, 'Vaporeon', 1, 2, False),
    (91, 'Vaporeon', 2, 1, False),
    (92, 'Omanyte', 0, 2, False),
    (93, 'Omastar', 1, 2, False),
    (94, 'Articuno', 2, 2, False),
    (95, 'Articuno', 2, 4, False),
    (96, 'Pikachu', 0, 0, False),
    (97, 'Pikachu', 0, 2, False),
    (98, 'Pikachu', 255, 4, False),
    (99, 'Pikachu', 255, 4, False),
    (100, 'Flying Pikachu', 255, 4, False),
    (101, 'Surfing Pikachu', 255, 4, False),
    (102, 'Surfing Pikachu', 255, 4, False),
    (103, 'Raichu', 2, 0, False),
    (104, 'Raichu', 2, 2, False),
    (105, 'Magnemite', 0, 0, False),
    (106, 'Magnemite', 0, 3, False),
    (107, 'Magneton', 2, 0, False),
    (108, 'Magneton', 2, 3, False),
    (109, 'Voltorb', 0, 2, False),
    (110, 'Electrode', 2, 3, False),
    (111, 'Electrode', 2, 2, False),
    (112, 'Electabuzz', 255, 4, False),
    (113, 'Electabuzz', 2, 0, False),
    (114, 'Jolteon', 1, 2, False),
    (115, 'Jolteon', 2, 1, False),
    (116, 'Zapdos', 2, 2, False),
    (117, 'Zapdos', 2, 0, False),
    (118, 'Zapdos', 2, 4, False),
    (119, 'Sandshrew', 0, 1, False),
    (120, 'Sandslash', 1, 1, False),
    (121, 'Diglett', 0, 0, False),
    (122, 'Dugtrio', 2, 0, False),
    (123, 'Mankey', 0, 2, False),
    (124, 'Primeape', 1, 2, False),
    (125, 'Machop', 0, 0, False),
    (126, 'Machoke', 1, 1, False),
    (127, 'Machamp', 2, 1, False),
    (128, 'Geodude', 0, 1, False),
    (129, 'Graveler', 1, 1, False),
    (130, 'Golem', 1, 1, False),
    (131, 'Onix', 0, 3, False),
    (132, 'Cubone', 0, 1, False),
    (133, 'Marowak', 1, 3, False),
    (134, 'Marowak', 1, 1, False),
    (135, 'Hitmonlee', 2, 3, False),
    (136, 'Hitmonchan', 2, 0, False),
    (137, 'Rhyhorn', 0, 2, False),
    (138, 'Rhydon', 1, 2, False),
    (139, 'Kabuto', 0, 2, False),
    (140, 'Kabutops', 2, 2, False),
    (141, 'Aerodactyl', 2, 2, False),
    (142, 'Abra', 0, 0, False),
    (143, 'Kadabra', 1, 0, False),
    (144, 'Alakazam', 2, 2, False),
    (145, 'Slowpoke', 255, 4, False),
    (146, 'Slowpoke', 0, 3, False),
    (147, 'Slowbro', 1, 3, False),
    (148, 'Gastly', 0, 1, False),
    (149, 'Gastly', 1, 3, False),
    (150, 'Haunter', 2, 3, False),
    (151, 'Haunter', 1, 1, False),
    (152, 'Gengar', 2, 1, False),
    (153, 'Drowzee', 0, 2, False),
    (154, 'Hypno', 2, 3, False),
    (155, 'Mr Mime', 2, 3, False),
    (156, 'Jynx', 1, 1, False),
    (157, 'Mewtwo', 2, 3, False),
    (158, 'Mewtwo', 255, 4, False),
    (159, 'Mewtwo', 255, 4, False),
    (160, 'Mew', 255, 4, False),
    (161, 'Mew', 2, 4, False),
    (162, 'Mew', 2, 2, False),
    (163, 'Pidgey', 0, 1, False),
    (164, 'Pidgeotto', 2, 1, False),
    (165, 'Pidgeot', 2, 3, False),
    (166, 'Pidgeot', 2, 1, False),
    (167, 'Rattata', 0, 0, False),
    (168, 'Raticate', 1, 0, False),
    (169, 'Spearow', 0, 3, False),
    (170, 'Fearow', 1, 3, False),
    (171, 'Clefairy', 2, 2, False),
    (172, 'Clefable', 2, 3, False),
    (173, 'Jigglypuff', 255, 4, False),
    (174, 'Jigglypuff', 0, 1, False),
    (175, 'Jigglypuff', 0, 0, False),
    (176, 'Wigglytuff', 2, 0, False),
    (177, 'Meowth', 0, 0, False),
    (178, 'Meowth', 0, 2, False),
    (179, 'Persian', 1, 2, False),
    (180, 'Farfetchd', 1, 2, False),
    (181, 'Doduo', 0, 3, False),
    (182, 'Dodrio', 1, 3, False),
    (183, 'Lickitung', 1, 2, False),
    (184, 'Chansey', 2, 0, False),
    (185, 'Kangaskhan', 2, 0, False),
    (186, 'Tauros', 1, 2, False),
    (187, 'Ditto', 2, 3, False),
    (188, 'Eevee', 0, 1, False),
    (189, 'Porygon', 1, 3, False),
    (190, 'Snorlax', 2, 0, False),
    (191, 'Dratini', 1, 2, False),
    (192, 'Dragonair', 2, 2, False),
    (193, 'Dragonite', 2, 4, False),
    (194, 'Dragonite', 2, 2, False),
    (195, 'Professor Oak', 1, 0, False),
    (196, 'Imposter Professor Oak', 2, 3, False),
    (197, 'Bill', 0, 0, False),
    (198, 'Mr Fuji', 1, 2, False),
    (199, 'Lass', 2, 3, False),
    (200, 'Imakuni', 255, 4, False),
    (201, 'Pokemon Trader', 2, 1, False),
    (202, 'Pokemon Breeder', 2, 1, False),
    (203, 'Clefairy Doll', 2, 1, False),
    (204, 'Mysterious Fossil', 0, 2, False),
    (205, 'Energy Retrieval', 1, 1, False),
    (206, 'Super Energy Retrieval', 255, 4, False),
    (207, 'Energy Search', 0, 1, False),
    (208, 'Energy Removal', 0, 2, False),
    (209, 'Super Energy Removal', 2, 3, False),
    (210, 'Switch', 0, 0, False),
    (211, 'Pokemon Center', 1, 2, False),
    (212, 'Poke Ball', 0, 0, False),
    (213, 'Scoop Up', 2, 0, False),
    (214, 'Computer Search', 2, 0, False),
    (215, 'Pokedex', 1, 3, False),
    (216, 'Plus Power', 1, 0, False),
    (217, 'Defender', 1, 0, False),
    (218, 'Item Finder', 2, 0, False),
    (219, 'Gust Of Wind', 0, 1, False),
    (220, 'Devolution Spray', 2, 3, False),
    (221, 'Potion', 0, 0, False),
    (222, 'Super Potion', 1, 1, False),
    (223, 'Full Heal', 1, 0, False),
    (224, 'Revive', 1, 0, False),
    (225, 'Maintenance', 1, 3, False),
    (226, 'Pokemon Flute', 1, 1, False),
    (227, 'Gambler', 0, 3, False),
    (228, 'Recycle', 0, 3, False),
]

SET_PROMO = 4
VENUSAUR_LV64, MEW_LV15 = 0x0A, 0xA1
RARITY_NAME = {0: "circle", 1: "diamond", 2: "star"}
CARDS = {c[0]: dict(id=c[0], name=c[1], rarity=c[2], set=c[3], energy=c[4]) for c in CARD_TABLE}


def norm(s):
    return re.sub(r"[^a-z0-9]", "", s.lower())


def candidates(rarity):
    """CreateCardPopCandidateList: not Energy, same rarity, not Promotional, in id order."""
    return [i for i, c in sorted(CARDS.items())
            if not c["energy"] and c["rarity"] == rarity and c["set"] != SET_PROMO]


class RNG:
    """UpdateRNGSources / Random from home/random.asm."""
    def __init__(self, r1, r2):
        self.r1, self.r2, self.cnt = r1 & 255, r2 & 255, 0

    def update(self):
        e, d = self.r1, self.r2
        a = (((d << 2) | (d >> 6)) & 255) ^ e
        carry = a & 1
        d ^= e
        e = self.cnt ^ e
        c2 = (e >> 7) & 1
        e = ((e << 1) | carry) & 255
        d = ((d << 1) | c2) & 255
        self.cnt = (self.cnt + 1) & 255
        self.r2, self.r1 = d, e
        return d ^ e

    def random(self, n):
        return (n * self.update()) >> 8


_CAND = {r: candidates(r) for r in (0, 1, 2)}


def pick_card(own_sum, own_xor, par_sum, par_xor):
    """DecideCardToReceiveFromCardPop -> card id."""
    d = (own_xor - par_xor) & 255
    e = (own_sum - par_sum) & 255
    if e == 5:
        return MEW_LV15 if d & 1 else VENUSAUR_LV64
    rarity = 2 if e < 64 else 1 if e < 154 else 0
    lst = list(_CAND[rarity])
    rng = RNG(d, e)
    n = len(lst)
    for i in range(n):
        j = rng.random(n)
        lst[i], lst[j] = lst[j], lst[i]
    return lst[0]


def name_hash(bs):
    s = x = 0
    for b in bs:
        s = (s + b) & 255
        x ^= b
    return s, x


def pulses_in(bs):
    return sum(9 - bin(b).count("1") for b in bs)     # start pulse + one per 0 bit


def discovery_name(k):
    nb = [0xFF] * 16
    nb[0] = (0xFF - k * VSTEP) & 0xFF
    return nb


def build_name(target_sum, target_xor, max_var=3):
    """16 bytes with the given sum/xor and as many 0xFF (pulse-free) bytes as possible."""
    if (target_sum ^ target_xor) & 1:
        return None
    for nvar in range(1, max_var + 1):
        fixed = 16 - nvar
        ts = (target_sum - fixed * 255) & 255
        tx = target_xor ^ (0xFF if fixed & 1 else 0)
        sol = None
        if nvar == 1:
            if ts == tx:
                sol = [ts]
        elif nvar == 2:
            for x in range(256):
                y = x ^ tx
                if (x + y) & 255 == ts:
                    sol = [x, y]
                    break
        else:
            best = None
            for x in range(256):
                for y in range(256):
                    z = tx ^ x ^ y
                    if (x + y + z) & 255 == ts:
                        cost = pulses_in([x, y, z])
                        if best is None or cost < best[0]:
                            best = (cost, [x, y, z])
            sol = best[1] if best else None
        if sol:
            nm = sol + [0xFF] * fixed
            assert name_hash(nm) == (target_sum & 255, target_xor & 255)
            return nm
    return None


# ------------------------------------------------------------------ solving
def find_card_ids(text):
    key = norm(text)
    ids = [i for i, c in CARDS.items() if norm(c["name"]) == key]
    return ids


def solve_own(observations):
    """observations: [(k, set of acceptable card names, normalised)] -> [(own_sum, own_xor)]"""
    out = []
    pre = [(name_hash(discovery_name(k)), names) for k, names in observations]
    for so in range(256):
        for xo in range(256):
            if (so ^ xo) & 1:
                continue
            ok = True
            for (ps, px), names in pre:
                if norm(CARDS[pick_card(so, xo, ps, px)]["name"]) not in names:
                    ok = False
                    break
            if ok:
                out.append((so, xo))
    return out


def partner_table(own_sum, own_xor):
    """card id -> list of (partner_sum, partner_xor) that give it."""
    table = {}
    for ps in range(256):
        for px in range(256):
            if (ps ^ px) & 1:
                continue
            table.setdefault(pick_card(own_sum, own_xor, ps, px), []).append((ps, px))
    return table


# ------------------------------------------------------------------ IR output
def signal_for_name(label, name_bytes, check=True):
    steps, payloads = build_auto_steps(name_bytes, ack_frames=ACK_FRAMES)
    if check:      # decode our own signal with a model of the game's receiver
        for p, pl in zip(steps, payloads):
            if pl is None:
                continue
            got, status = simulate_responder_handshake(raw_to_pulses_mc(to_raw_us(p)), pl)
            if status != "ok" or got != pl:
                raise RuntimeError(f"{label}: self-check failed")
    raw = to_raw_us(merge_steps(steps, GAP_MS * 1000))
    return ir_block(label, raw, FREQ, DUTY)


def ir_block(name, raw, freq, duty):
    assert len(raw) <= 1024, f"{name}: {len(raw)} timings > 1024"
    return ("#\n" f"name: {name}\n" "type: raw\n" f"frequency: {freq}\n"
            f"duty_cycle: {duty:.6f}\n" "data: " + " ".join(str(x) for x in raw) + "\n")


HEADER = "Filetype: IR signals file\nVersion: 1\n"


def write_discovery(outdir):
    text = HEADER + "".join(signal_for_name(f"CARD_{k:02d}", discovery_name(k)) for k in range(10))
    path = os.path.join(outdir, "CardPop_Discovery.ir")
    with open(path, "w") as fh:
        fh.write(text)
    return path


def write_rarity_files(own_sum, own_xor, player, outdir):
    table = partner_table(own_sum, own_xor)
    tag = re.sub(r"[^A-Za-z0-9]", "", player) or "player"
    by_rarity = {0: [], 1: [], 2: []}
    for cid in sorted(table):
        r = CARDS[cid]["rarity"]
        if cid == MEW_LV15:
            r = 2
        if r in by_rarity:
            by_rarity[r].append(cid)
    paths = []
    for r in (0, 1, 2):
        ids = sorted(by_rarity[r], key=lambda i: (norm(CARDS[i]["name"]), i))
        blocks = []
        for cid in ids:
            pairs = table[cid]
            nm = None
            for ps, px in pairs:                         # prefer names that need very few pulses
                nm = build_name(ps, px, max_var=2)
                if nm:
                    break
            if nm is None:
                nm = build_name(*pairs[0])
            assert pick_card(own_sum, own_xor, *name_hash(nm)) == cid
            label = re.sub(r"[^A-Za-z0-9]", "", CARDS[cid]["name"]) + f"_{cid}"
            blocks.append(signal_for_name(label, nm))
        path = os.path.join(outdir, f"CardPop_{tag}_{RARITY_NAME[r]}.ir")
        with open(path, "w") as fh:
            fh.write(HEADER + "".join(blocks))
        paths.append((path, len(ids)))
    return paths


# ------------------------------------------------------------------ command line
def parse_args(argv):
    opts = {"cards": {}}
    for a in argv:
        m = re.match(r"--([a-z0-9-]+)(?:=(.*))?$", a, re.I)
        if not m:
            raise SystemExit(f"cannot parse argument: {a}")
        k, v = m.group(1).lower(), m.group(2)
        mc = re.fullmatch(r"card([0-9])", k)
        if mc:
            if v and v.strip():
                opts["cards"][int(mc.group(1))] = v.strip()
        elif k in ("player", "outdir"):
            if v and v.strip():
                opts[k] = v.strip()
        elif k in ("sum", "xor"):
            if v and v.strip():
                opts[k] = int(v)
        elif k in ("discovery", "list-cards"):
            opts[k] = True
        else:
            raise SystemExit(f"unknown option --{k}  (see the top of this file)")
    return opts


def ask(prompt):
    try:
        return input(prompt).strip()
    except EOFError:
        return ""


def interactive():
    opts = {"cards": {}}
    print("Card Pop! generator.  Press Enter to skip any question.\n")
    v = ask("Your in-game player name (only used for file names): ")
    if v:
        opts["player"] = v
    print("\nWhich card did each discovery signal give you? (empty = no result / failed)")
    for k in range(10):
        v = ask(f"  CARD_{k:02d}: ")
        if v:
            opts["cards"][k] = v
    return opts


def list_cards():
    for r in (2, 1, 0):
        print(f"\n== {RARITY_NAME[r]} ==")
        print(", ".join(sorted({CARDS[i]["name"] for i in candidates(r)} | ({"Mew"} if r == 2 else set()))))


def main():
    if len(sys.argv) == 1:
        opts = interactive()
    else:
        opts = parse_args(sys.argv[1:])
    outdir = opts.get("outdir", ".")
    os.makedirs(outdir, exist_ok=True)

    if opts.get("list-cards"):
        list_cards()
        return
    if opts.get("discovery"):
        print("wrote", write_discovery(outdir))
        return

    player = opts.get("player", "")
    own = None
    if "sum" in opts and "xor" in opts:
        own = (opts["sum"] & 255, opts["xor"] & 255)
        if (own[0] ^ own[1]) & 1:
            raise SystemExit("sum and xor must have the same parity (their lowest bits are equal)")
    elif opts["cards"]:
        obs = []
        for k, text in sorted(opts["cards"].items()):
            ids = find_card_ids(text)
            obtainable = [i for i in ids if i in _all_obtainable()]
            if not obtainable:
                names = sorted({c["name"] for c in CARDS.values() if not c["energy"]})
                close = difflib.get_close_matches(text, names, n=4, cutoff=0.5)
                raise SystemExit(f"--card{k}: '{text}' is not a card Card Pop! can give."
                                 + (f"  Did you mean: {', '.join(close)}?" if close else ""))
            obs.append((k, {norm(text)}))
        print(f"Solving your save's name hash from {len(obs)} result(s)...")
        cand = solve_own(obs)
        if not cand:
            raise SystemExit("No hash fits these results. Check the card names and which CARD_xx gave "
                             "which card, and that you used the CardPop_Discovery.ir signals. "
                             "(Other game versions may behave differently.)")
        if len(cand) > 1:
            raise SystemExit(f"{len(cand)} hashes still fit - I need more results to be sure. "
                             "Run more of CARD_00..CARD_09 and add them.")
        own = cand[0]
    else:
        print("No results given - writing the discovery file instead.")
        print("wrote", write_discovery(outdir))
        print("Run CARD_00..CARD_09 on your game, then run this script again with the cards you got.")
        return

    print(f"Own name hash: sum={own[0]} xor={own[1]}   (use --sum={own[0]} --xor={own[1]} next time)")
    print("Prediction for the discovery signals (compare with what you saw):")
    for k in range(10):
        c = CARDS[pick_card(*own, *name_hash(discovery_name(k)))]
        print(f"  CARD_{k:02d} -> {c['name']}")
    print("Generating files (a few seconds)...")
    for path, n in write_rarity_files(*own, player, outdir):
        print(f"wrote {path}  ({n} cards)")


_OBT = None


def _all_obtainable():
    global _OBT
    if _OBT is None:
        _OBT = set(_CAND[0]) | set(_CAND[1]) | set(_CAND[2]) | {MEW_LV15}
    return _OBT


if __name__ == "__main__":
    main()
