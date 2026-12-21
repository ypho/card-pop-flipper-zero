# Card Pop! for the Flipper Zero

Pokemon Trading Card Game (Game Boy Color, English)

This tool lets a Flipper Zero trigger the Card Pop! exchange in the Game Boy Color game *Pokémon Trading Card Game*. The
game then gives you a card without a second Game Boy. You choose which card by choosing which signal you send.

Version 1.0, 21 December 2026.

<img src="./images/discovery.png" alt="CardPop Discovery" height="256">
<img src="./images/card_pop.png" alt="CardPop Discovery" height="256">
<img src="./images/cards.png" alt="CardPop Cards" height="256">

## Requirements

- Game Boy Color
- Original English cartridge of *Pokémon Trading Card Game* (tested with the USA version)
- Flipper Zero (tested with firmware 1.5.1)
- Computer with Python 3.8 or later (macOS has it pre-installed)

## What is in the package

| File                   | Purpose                                                                             |
|------------------------|-------------------------------------------------------------------------------------|
| `CardPop_Discovery.ir` | Ten test "cards", `CARD_00` to `CARD_09`. These are used to determine the baseline. |
| `cardpop.py`           | Converts your discovery results into separate .ir files.                            |

## How to use it

### 1. Copy the discovery file to the Flipper

Copy `CardPop_Discovery.ir` to the `infrared` folder on the Flipper's SD card. Use qFlipper or a card reader. For
example `SD Card/infrared/TCG`.

### 2. Send the discovery signals

1. Start the game and open Card Pop!.
2. Stay on the screen that says to position the game boy colors. Do not press A or B.
3. On the Flipper, open Infrared, then Saved Remotes, then `CardPop_Discovery`.
4. Hold the Flipper's infrared window close to the Game Boy's infrared window (about 2-3 cm).
5. Select `CARD_00` and press OK. The full signal takes about 3 seconds.
6. Write down the card the game gives you.
7. Repeat for `CARD_01` to `CARD_09`.

Some pops fail. The game then shows "The pop wasn't successful". Send the same signal again, or skip it. Other times it
may be that the results are different for the same card. To be sure, you can send the same `CARD_`-signal multiple
times. You need at least 3 successful results, but five or six are more accurate.

### 3. Run the script

Open a terminal in the folder with `cardpop.py`. Give the script your results:

```
python3 cardpop.py --player=YPHO --card0=Farfetchd --card1="Pokemon Flute" --card2=Vaporeon
```

`--card0` is the card you got from `CARD_00`, `--card1` the card from `CARD_01`, etc. Leave out any cards that failed,
these are not used.

You can also run `python3 cardpop.py` without options. The script then asks for each value. Press Enter to skip a
value.

If the data is correct, a hash will be generated and printed. You can use it in the future with `--sum` and `--xor` to
skip the discovery step.

### 4. Copy the new files to the Flipper

The script writes three files, based on the in-game rarity.

- `CardPop_<player_name>_circle.ir`
- `CardPop_<player_name>_diamond.ir`
- `CardPop_<player_name>_star.ir`

Together they hold a signal for every card your game can give you, 202 in total. Each signal is named after the card and
its card number, for example `Charizard_50`. Copy the files to the Flipper and send a signal the same way as in step 2.

## Options

| Option                 | Meaning                                                                                                                       |
|------------------------|-------------------------------------------------------------------------------------------------------------------------------|
| `--player=NAME`        | Your in-game name. It is only used in the file names.                                                                         |
| `--card0` to `--card9` | The card you got from `CARD_00` to `CARD_09`. Use the name on the card. Capitals, spaces and punctuation do not matter.       |
| `--sum=N --xor=N`      | Your hash, if you already know it. The script prints it after the first run. With these options you do not need card results. |
| `--outdir=DIR`         | The folder for the output files. The default is the current folder.                                                           |
| `--discovery`          | Write only the discovery file.                                                                                                |
| `--list-cards`         | List all obtainable cards by rarity.                                                                                          |

An option with no value is ignored. If you give no results at all, the script writes the discovery file.

## If something goes wrong

| Message or problem                                         | What to do                                                                                |
|------------------------------------------------------------|-------------------------------------------------------------------------------------------|
| "hashes still fit - I need more results"                   | Send more discovery signals and add the cards.                                            |
| "No hash fits these results"                               | Check the card names and the signal numbers. One or more cards may be wrong.              |
| "is not a card Card Pop! can give"                         | Check the spelling. The message suggests close names.                                     |
| The game says "The pop wasn't successful"                  | Send the signal again. Some signals fail more often than others. Move the Flipper closer. |
| The Flipper keeps sending and the Back button does nothing | Hold Left and Back together for about 5 seconds to restart the Flipper.                   |

## Terms

**Partner name.** The name of the other player. In a real Card Pop! exchange the other Game Boy sends it. Here the
Flipper sends a made-up one.

**Hash.** Two numbers calculated from a name of 16 bytes: the sum of all bytes (keeping the last 8 bits) and the XOR of
all bytes. The game uses the hash of your save name and the hash of the partner name to choose the card.

**Discovery signal.** A signal with a fixed partner name. The card it gives depends on your save, so the result tells
the script what your hash is.

## Techy stuff

You don't need to understand this, but it explains how the game chooses the card and how the Flipper sends a signal.

### How the game chooses the card

The game subtracts the partner's hash from your hash. The difference in the sum chooses the rarity:

| Difference in the sum | Result       |
|-----------------------|--------------|
| exactly 5             | Mew Lv15     |
| below 64              | star card    |
| 64 to 153             | diamond card |
| 154 to 255            | circle card  |

The game then makes a list of all matching cards that are not Energy and not promotional cards. It shuffles the list
with a random number generator that starts from the two differences, and gives you the first card.

Your save name has 16 bytes. Two of them are random bytes that the game writes when you enter your name. They count in
the hash, so your typed name alone does not tell the script your hash. That is why the discovery step is needed.

`Venusaur Lv64` cannot be obtained. The game has a parity error that makes the choice always fall on `Mew Lv15`.

### What a signal sends

Every signal has the same six parts. Only the name in part 2 changes.

1. **Request.** The Flipper sends the byte `AA` twice. This tells the game that a partner is present.
2. **Write the name.** The Flipper sends `AA`, waits about 3 ms, and sends this packet. It writes the partner name to
   address `C500`.
3. **Write flag 1.** The Flipper sends `AA` and a packet that writes `00` to address `C5F3`. This marks the partner as
   new.
4. **Write flag 2.** The Flipper sends `AA` and a packet that writes `00` to address `C5EA`. This clears the error code.
5. **Close.** The Flipper sends `AA` and a packet that ends the session.
6. **Acknowledge.** The Flipper sends the byte `33` thirty times, so that the game can finish closing.

There is a pause of 500 ms between the parts. A whole signal takes about 2.7 seconds.

### The bytes for CARD_01

All values are in hexadecimal. `CARD_00` is identical except that the first name byte is `FF`.

Part 2, write the name (28 bytes):

```
49 52  FF 03 FF FF 00 C5 10 FF  2C  EF FF FF FF FF FF FF FF FF FF FF FF FF FF FF  20
```

Part 3, write flag 1 (13 bytes):

```
49 52  FF 03 FF FF F3 C5 01 FF  48  00  00
```

Part 4, write flag 2 (13 bytes):

```
49 52  FF 03 FF FF EA C5 01 FF  51  00  00
```

Part 5, close (11 bytes):

```
49 52  FF 00 FF FF FF FF FF FF  07
```

How to read a packet:

- `49 52` marks the start of a packet.
- The next 8 bytes are the registers of the Game Boy's processor. The second byte is the command: `03` means "receive
  data", `00` means "close". In a write packet, the fifth and sixth bytes are the target address, low byte first, and
  the seventh byte is the number of data bytes. The game ignores the `FF` bytes.
- The next byte is a checksum of the 8 register bytes. It is the sum of those bytes, negated.
- A write packet then holds the data bytes, followed by a checksum of the data bytes.

### The partner names of the discovery signals

Each name has 16 bytes. All are `FF`, except the first byte.

| Signal    | First byte | Sum | XOR |
|-----------|------------|-----|-----|
| `CARD_00` | `FF`       | 240 | 0   |
| `CARD_01` | `EF`       | 224 | 16  |
| `CARD_02` | `DF`       | 208 | 32  |
| `CARD_03` | `CF`       | 192 | 48  |
| `CARD_04` | `BF`       | 176 | 64  |
| `CARD_05` | `AF`       | 160 | 80  |
| `CARD_06` | `9F`       | 144 | 96  |
| `CARD_07` | `8F`       | 128 | 112 |
| `CARD_08` | `7F`       | 112 | 128 |
| `CARD_09` | `6F`       | 96  | 144 |

The game never reads the name as text. It only adds and XORs the bytes. A byte of `FF` needs no infrared pulse, which
keeps the signals short.

### How one byte is sent

The Game Boy's infrared port has no carrier. It sees only light on or light off.

- A byte is a start pulse followed by 8 bits, least significant bit first.
- A pulse means the bit is 0. No pulse means the bit is 1.
- Each pulse lasts about 30 µs. One byte takes about 1.1 ms.
- The Flipper sends each pulse as a burst on a 455 kHz carrier at 50 % duty cycle. The Game Boy's sensor responds to the
  whole burst. A 1 MHz carrier at 100 % duty cycle made the Flipper keep sending, so the tool does not use it.

The pulses are placed in the middle of the time window in which the game samples each bit. This makes the signal less
sensitive to small timing differences.

## Disclaimers

- The tool was built from the public disassembly of the English game (github.com/pret/poketcg).
- It was tested on one Game Boy Color, one English cartridge (DMG-AXQE-USA) and a Flipper Zero on firmware 1.5.1. Other
  game versions or regions may use other cards or other addresses.
- A signal does not always work. Failure rates differ per signal. Retrying the signal may yield different results.
- If you change your in-game name or start a new save, the hash changes. Run the discovery step again before generating
  new .ir files.
- The Flipper doesn't read the Game Boy's answers. It sends its part blind.

## Source

The protocol and the card choice come from the `pret/poketcg` project, in particular the files `ir_core.asm`,
`ir_functions.asm`, `card_pop.asm`, `random.asm` and `cards.asm`.
