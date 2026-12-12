<div style="display: flex; justify-content: space-between; align-items: center; gap: 1rem;">
  <h1 style="margin: 0;">System 11 WiFi Module Installation and Use Manual</h1>
  <button onclick="window.print()" style="white-space: nowrap;">
    <span aria-hidden="true">🖨️</span> Print This Guide
  </button>
</div>

Indicators, installation steps, WiFi setup, and operational notes for SYS11.WiFi.

## Which board do you have?

This manual covers the **original Warped Pinball board**.  If you have this board, don't worry: it is still
fully supported and fully software compatible, and it gets the same features and
updates as the newer board.  If you have the newer board (on the right below), you need the [System 11 manual for the newer board](manual.md).

| Original board (this manual) | Newer board |
| --- | --- |
| ![Original Warped Pinball System 11 / System 9 board](../../img/sys11/board.png) | ![Newer Warped Pinball Vector board](../../img/sys11/sys9_new_board.png) |
|  |

**Have the newer board?** Use the
[System 11 installation manual for the new board](manual.md) instead.

## Table of contents

- [Which board do you have?](#which-board-do-you-have)
- [How it works](#how-it-works)
- [Indicators and controls](#indicators-and-controls)
- [Disclaimer](#disclaimer)
- [Hardware installation](#hardware-installation)
- [Victor's System 11 replacement board](#victors-system-11-replacement-board)
- [Connecting to local WiFi](#connecting-to-local-wifi)
- [IP addresses](#ip-addresses)
- [Web interface](#web-interface)
- [Sound at power-up](#sound-at-power-up)
- [Support](#support)
- [Appendix: RottenDog MPU9211 board](#appendix-rottendog-mpu9211-board)

## How it works

The SYS11.WiFi board installs between the processor chip and the game’s main board, mimicking the RAM chip that stores game settings. Gameplay remains unchanged while the board stores RAM values in permanent memory, eliminating batteries or NVRAM modifications. Installation requires no soldering or permanent changes.

## Indicators and controls

| ![Original board with the WiFi Status LED, WiFi Configure Button and Status LED marked](../../img/sys11/board.png) | WiFi Status LED <br>-Fast blink: AP Mode <br>-Slow Blink: Joining WiFi<br>-Solid ON: WiFi joined<br><br>WiFi Configure Button: Hold during power up and release when LED flashes for AP setup mode<br><br>Status LED<br>-fast blink: installation fault |
| --- | --- |

## Disclaimer

Removing and reseating chips carries risk. Work with the game powered off but grounded, discharge static on the metal backplane, and verify sockets and ICs are fully seated. Ensure correct fuse sizes. Warped Pinball offers email support but cannot be liable for damage.

## Hardware installation

1. Remove the main processor (`MC6802`) from the game board and insert it into the SYS11.WiFi socket, confirming pins are straight and fully seated.

![MC6802 processor location on the System 11 main board](../../img/sys11/chip_location.png)

2. Insert the supplied pin-strip headers into the main-board processor socket, pressing firmly until fully seated.

![Pin strip headers](../../img/sys11/pin_strip.jpg)

3. Place the round-pin chip carrier into the headers, ensuring all pins seat completely. In some kits this socket is pre-installed on the Vector board; if so, you may skip this step.

![Round pin chip carrier](../../img/sys11/socket.jpg)

4. Attach the adhesive standoff to the SYS11.WiFi board with the provided plastic screw, remove the backing, and align the board with the socket. Inspect all corners to confirm proper seating.

![Standoff attached to the board](../../img/sys11/standoff.png)

5. <a id="reset-clip"></a>Clip the white wire with the micro clip to the junction of `R55` and `R56` (either component on the correct side). This synchronizes resets on power-up.

Clip location at R55 and R56:

![Reset clip location at R55 and R56](../../img/sys11/clip_to_location.png)

Completed installation:

![Board installed on a System 11 main board](../../img/sys11/sys11_installed.png)

After installation the game operates normally while SYS11.WiFi provides NVRAM service. Additional features require WiFi configuration.

---

## Victor's System 11 replacement board

| Installed board | Reset clip location |
| --- | --- |
| ![SYS11.WiFi board installed on Victor's System 11 replacement board](../../img/sys11/victor_board_installed.png) | ![Reset clip location on Victor's System 11 replacement board](../../img/sys11/victor_board_clip_location.png) |

---

## Connecting to local WiFi

1. Power on the machine; the WiFi status LED blinks fast (AP mode).
2. Join the **Warped Pinball** network from a phone or computer and ignore “no internet” warnings.

![Join the Warped Pinball network](../../img/sys11/Installation_select_AP.png)

3. If a captive portal does not appear, open a browser to reach the configuration page.

![Sign in to the configuration page](../../img/sys11/Installation_sign_in_button.png)

4. On the configuration page:
   - Select your WiFi SSID and password.
   - Choose your game from the dropdown or select **GenericSystem11** if not listed.
   - Set an admin password (required) to protect actions such as clearing scores.
   - If the board previously joined a network, its last IP address appears on this screen.

![Configuration page](../../img/sys11/Installation_AP_setup_screen.png)

5. Click **Save**, power-cycle the machine, and allow it to reconnect. Slow blinking means it is joining; solid indicates a successful connection.
6. If joining fails (slow blink for several minutes), power down, hold the WiFi setup button, power up, release when any LED blinks rapidly, and repeat setup.

**Pro Tip:** To re-enter configuration mode later, hold the WiFi config button during power-up and release when the LED blinks rapidly.

## IP addresses

- The router assigns an IP address to each SYS11.WiFi device (e.g., `192.168.1.239`).
- Access the machine by entering its IP address in a browser on the same network.
- Machines periodically display their IP address on the game display; note changes if the router reassigns addresses.
- For stability, configure a static IP in your router once the device is visible in the connected devices list.

Example: IP address `192.168.1.189` displayed on a Pin•Bot machine.

![IP address shown on a Pin•Bot display](../../img/sys11/ip_on_display.png)

## Web interface

- **Game name** is shown in the upper left. If it is not correct, check your AP mode configuration.
- **Navigation** is in the upper right.
- Note the 20-position leaderboard — it will fill up as you play new games.

![Main web page](../../img/sys11/Installation_vector_screen_main.png)

- A game in play is shown on the same screen (see below).
- Note the ball in play and scores update as you play.
- Something not looking correct? Check your ROM version. On game bootup the ROM version is generally displayed on the screen — make sure you pick that ROM version when configuring your Warped Pinball board in AP mode. If you have a ROM that isn't supported, please contact us; we add ROMs regularly.

![Game in play web page](../../img/sys11/Installation_vector_screen_game_in_play.png)

- Click on **Players** to see and edit the active players list.
- All players get individual best boards.
- Initials are entered on the left and full name on the right.

![Players web page](../../img/sys11/Installation_vector_screen_players.png)

- The top of the admin page shows several setup options.
- **Tournament mode** just saves all scores to the tournament list (and not your normal leaderboard).
- **Score claim: on machine** will cause all players to enter initials to claim their scores after playing (this also records to the individual best boards).
- If you don't want to enter initials every play, you can try **Web interface** — with this feature you claim your score on a web browser after you play.
- Then a section of **adjustment profiles** — use the normal coin door buttons to set up a profile, then enter a name and click capture here to save those settings. You can save and restore up to four.
- Normally the display will show the IP address in attract mode; you can turn this off here.
- Prevent automatic credit awards during initials entry by setting adjustments 18, 19, 20, and 21 to `0` using the coin-door controls.

![Admin page, top](../../img/sys11/Installation_vector_screen_admin_top.png)

**Example of score claim on front page (note the section at the bottom of the screen)**

![Example of score claim on front page](../../img/sys11/Installation_vector_screen_score_claim.png)

- **Software update process:** just check the Yellow button — it will let you know when there is a software update available.
- The button will also show if the update server was unreachable — if so, just look again later.
- **Upload Developer Build** is used for test versions when directed by Warped Pinball staff.
- The remaining button controls are self-explanatory.

![Admin page, bottom](../../img/sys11/Installation_vector_screen_admin_bottom.png)

- Use the WiFi status to determine if you have a strong connection.
- Switch diagnostics are shown in the grid of colors at the end of the admin page.

![Admin page, switch diagnostics](../../img/sys11/Installation_vector_screen_admin_end.png)

**A note about the software update process:** The Yellow button is the preferred method and takes about 2 minutes to complete. The game will automatically reboot at the end of the process. Check the bottom of any page for the currently installed software version (note that each type of game — WPC, System 11, Data East, EM, etc. — has its own version numbers). In case of trouble (unusual), there is an available program to reload the software via USB cable from a computer. See the [instructions here](https://github.com/warped-pinball/trench-coat/blob/main/Trench-Coat-Install-Guide.md).

Watch the [features video](https://youtu.be/eGVe5E9X-2I) and send ideas via [WarpedPinball.com](https://WarpedPinball.com).

## Sound at power-up

Some System 11B and 11C games make a sound at power-up. There is a jumper included in your kit to prevent this sound.

You can add a capacitor to the sound board right on top of (in parallel with) the existing capacitor `C15`; a 4.7 µF capacitor rated 10 V or more works well. Or use the included jumper as shown in the pictures below: jumper the test point loop on Vector to the left side of capacitor `C15`.

Sound board, with the connection area circled:

![Sound board with the connection area circled](../../img/sys11/sound_board.png)

Jumper location on your Vector board:

![Jumper location on the Vector board](../../img/sys11/sound_clip_location1.png)

Jumper location on the sound board:

![Jumper location on the sound board](../../img/sys11/sound_clip_location2.png)

## Support

Need help or have feature ideas? Visit [WarpedPinball.com](https://WarpedPinball.com).

This Warped Pinball product is patent pending.

---

## Appendix: RottenDog MPU9211 board

### Overview

Games that have been converted to a RottenDog `MPU9211` processor board run the same System 11 ROMs, but the replacement board is not a perfect electrical match for the original Williams CPU board. Vector still installs the same way — in place of the main processor — but a small modification on the RottenDog board is recommended to get reliable results.

### Disclaimer

Removing and reseating chips carries risk, and modifying a resistor on the RottenDog board is a permanent hardware change. Work with the game powered off but grounded, discharge static on the metal backplane, and verify sockets and ICs are fully seated before powering up. Warped Pinball offers email support but cannot be liable for damage to your RottenDog board or game.

### Resistor R42 modification

RottenDog `MPU9211` boards typically ship with `R42` at **33k ohms**. Warped Pinball recommends changing `R42` to **10k ohms** so the processor comes out of the reset state cleanly with Vector installed.

![R42 location on RottenDog board](../../img/sys11/rottendog_r42_location.png)

1. Locate `R42` on the RottenDog board (pictured above).
2. Remove the existing 33k resistor.
3. Install a 10k resistor in its place.

If you have questions about this modification, contact Warped Pinball before making changes.

### Installing Vector

| ![Vector install location on RottenDog board](../../img/sys11/rottendog_install_location.png) | **Note:** This photo shows the original Warped Pinball System 11 board. The newer System 11 board installs in a similar way, but rotated 180 degrees from the photo shown.<br><br>In all cases, make sure pin 1 on the Warped Pinball board and pin 1 on the processor chip both line up with pin 1 on the host board. |
| --- | --- |

1. Power off the machine.
2. Remove the main processor chip from the RottenDog `MPU9211` board and install it into Vector's 40-pin socket, matching pin #1 and checking for bent pins.
3. Install Vector onto the RottenDog board the same way it installs on an original Williams System 11 CPU board — see [Hardware installation](#hardware-installation) for the general procedure and photos.

Close-up of the clip location on the RottenDog board:

![Clip location close-up on RottenDog board](../../img/sys11/rottendog_install_clip.png)
