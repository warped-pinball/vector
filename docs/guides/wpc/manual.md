<div style="display: flex; justify-content: space-between; align-items: center; gap: 1rem;">
  <h1 style="margin: 0;">WPC Vector Installation and Use Manual</h1>
  <button onclick="window.print()" style="white-space: nowrap;">
    <span aria-hidden="true">🖨️</span> Print This Guide
  </button>
</div>



How the Vector board installs, what the LEDs mean, and how to bring a classic Williams/Bally WPC machine online.

## Which board do you have?

There are two versions of the WPC Vector board. Both run the same software and are fully supported, and this manual covers both.

| Original board (single-color LEDs) | Newer board (color Status LED) |
| :---: | :---: |
| ![Original Warped Pinball WPC Vector board](../../img/wpc/manual/WPC_Board_Controls.png) | ![Newer Warped Pinball WPC Vector board with color Status LED](../../img/wpc/manual/WPC_new_board_controls.png) |

See [Indicators and controls](#indicators-and-controls) for the LED codes on each board.

## Table of contents

- [Which board do you have?](#which-board-do-you-have)
- [How it works](#how-it-works)
- [Indicators and controls](#indicators-and-controls)
- [LED codes](#led-codes)
- [Disclaimer](#disclaimer)
- [Hardware installation](#hardware-installation)
- [Connecting to local WiFi](#connecting-to-local-wifi)
- [IP addresses](#ip-addresses)
- [Web interface and spotting trouble](#web-interface-and-spotting-trouble)
- [Appendix: Weebly WPC board modifications](#appendix-weebly-wpc-board-modifications)
- [Appendix: PinSound Rocket CPU board modification](#appendix-pinsound-rocket-cpu-board-modification)

## How it works

Vector sits between the processor chip and the game’s main board so it can act like the RAM chip where settings are stored. Gameplay continues unchanged. the same ROM runs on the same processor. Vector stores RAM values in on-board permanent memory. On original Williams/Bally CPU boards and Rotten Dog replacement boards, installation requires no permanent modification or soldering. Some other replacement CPU boards (Weebly WPC, PinSound Rocket CPU) need a small soldered modification first. See the appendices.

## Indicators and controls

The two boards differ only in how they show status. The original board has a single-color Status LED and a separate WiFi Status LED that blink slow or fast, and the newer board has one color-changing Status LED that blinks color codes.

### Original board (single-color LEDs)

| ![Williams/Bally WPC install photo](../../img/wpc/manual/WPC_Board_Controls.png) | WiFi Status LED <br>-Fast blink: AP Mode <br>-Slow Blink: Joining WiFi<br>-Solid ON: WiFi joined<br><br>WiFi Configure Button: Hold during power up and release when LED flashes for AP setup mode<br><br>Status LED<br>-fast blink: installation fault |
| --- | --- |

### Newer board (color Status LED)

| ![Newer WPC Vector board with the color Status LED](../../img/wpc/manual/WPC_new_board_controls.png) | <strong>Status LED:</strong><br><span style="white-space:nowrap"><svg width="18" height="18" viewBox="0 0 18 18" style="vertical-align:middle"><g stroke="#f5d90a" stroke-width="1.6" stroke-linecap="round"><line x1="13.5" y1="9.0" x2="17.0" y2="9.0"/><line x1="9.0" y1="13.5" x2="9.0" y2="17.0"/><line x1="4.5" y1="9.0" x2="1.0" y2="9.0"/><line x1="9.0" y1="4.5" x2="9.0" y2="1.0"/></g><circle cx="9" cy="9" r="3.2" fill="#f5d90a"/></svg><svg width="18" height="18" viewBox="0 0 18 18" style="vertical-align:middle"><g stroke="#f5d90a" stroke-width="1.6" stroke-linecap="round"><line x1="13.5" y1="9.0" x2="17.0" y2="9.0"/><line x1="12.2" y1="12.2" x2="14.7" y2="14.7"/><line x1="9.0" y1="13.5" x2="9.0" y2="17.0"/><line x1="5.8" y1="12.2" x2="3.3" y2="14.7"/><line x1="4.5" y1="9.0" x2="1.0" y2="9.0"/><line x1="5.8" y1="5.8" x2="3.3" y2="3.3"/><line x1="9.0" y1="4.5" x2="9.0" y2="1.0"/><line x1="12.2" y1="5.8" x2="14.7" y2="3.3"/></g><circle cx="9" cy="9" r="3.2" fill="#f5d90a"/></svg> &nbsp;Trying to join WiFi</span><br><span style="white-space:nowrap"><svg width="18" height="18" viewBox="0 0 18 18" style="vertical-align:middle"><g stroke="#2fae4a" stroke-width="1.6" stroke-linecap="round"><line x1="13.5" y1="9.0" x2="17.0" y2="9.0"/><line x1="9.0" y1="13.5" x2="9.0" y2="17.0"/><line x1="4.5" y1="9.0" x2="1.0" y2="9.0"/><line x1="9.0" y1="4.5" x2="9.0" y2="1.0"/></g><circle cx="9" cy="9" r="3.2" fill="#2fae4a"/></svg><svg width="18" height="18" viewBox="0 0 18 18" style="vertical-align:middle"><g stroke="#2fae4a" stroke-width="1.6" stroke-linecap="round"><line x1="13.5" y1="9.0" x2="17.0" y2="9.0"/><line x1="12.2" y1="12.2" x2="14.7" y2="14.7"/><line x1="9.0" y1="13.5" x2="9.0" y2="17.0"/><line x1="5.8" y1="12.2" x2="3.3" y2="14.7"/><line x1="4.5" y1="9.0" x2="1.0" y2="9.0"/><line x1="5.8" y1="5.8" x2="3.3" y2="3.3"/><line x1="9.0" y1="4.5" x2="9.0" y2="1.0"/><line x1="12.2" y1="5.8" x2="14.7" y2="3.3"/></g><circle cx="9" cy="9" r="3.2" fill="#2fae4a"/></svg> &nbsp;WiFi joined, all OK</span><br><span style="white-space:nowrap"><svg width="18" height="18" viewBox="0 0 18 18" style="vertical-align:middle"><g stroke="#6a2c91" stroke-width="1.6" stroke-linecap="round"><line x1="13.5" y1="9.0" x2="17.0" y2="9.0"/><line x1="9.0" y1="13.5" x2="9.0" y2="17.0"/><line x1="4.5" y1="9.0" x2="1.0" y2="9.0"/><line x1="9.0" y1="4.5" x2="9.0" y2="1.0"/></g><circle cx="9" cy="9" r="3.2" fill="#6a2c91"/></svg><svg width="18" height="18" viewBox="0 0 18 18" style="vertical-align:middle"><g stroke="#6a2c91" stroke-width="1.6" stroke-linecap="round"><line x1="13.5" y1="9.0" x2="17.0" y2="9.0"/><line x1="12.2" y1="12.2" x2="14.7" y2="14.7"/><line x1="9.0" y1="13.5" x2="9.0" y2="17.0"/><line x1="5.8" y1="12.2" x2="3.3" y2="14.7"/><line x1="4.5" y1="9.0" x2="1.0" y2="9.0"/><line x1="5.8" y1="5.8" x2="3.3" y2="3.3"/><line x1="9.0" y1="4.5" x2="9.0" y2="1.0"/><line x1="12.2" y1="5.8" x2="14.7" y2="3.3"/></g><circle cx="9" cy="9" r="3.2" fill="#6a2c91"/></svg> &nbsp;AP mode: join with your phone</span><br><br><span style="white-space:nowrap"><svg width="18" height="18" viewBox="0 0 18 18" style="vertical-align:middle"><circle cx="9" cy="9" r="6.5" fill="#d7262b" stroke="#00000033" stroke-width="1"/></svg><svg width="18" height="18" viewBox="0 0 18 18" style="vertical-align:middle"><circle cx="9" cy="9" r="6.5" fill="#f5d90a" stroke="#00000033" stroke-width="1"/></svg> &nbsp;Hardware installation issue</span><br><span style="white-space:nowrap"><svg width="18" height="18" viewBox="0 0 18 18" style="vertical-align:middle"><circle cx="9" cy="9" r="6.5" fill="#283a8f" stroke="#00000033" stroke-width="1"/></svg><svg width="18" height="18" viewBox="0 0 18 18" style="vertical-align:middle"><circle cx="9" cy="9" r="6.5" fill="#f5d90a" stroke="#00000033" stroke-width="1"/></svg> &nbsp;WiFi password wrong</span><br><span style="white-space:nowrap"><svg width="18" height="18" viewBox="0 0 18 18" style="vertical-align:middle"><circle cx="9" cy="9" r="6.5" fill="#283a8f" stroke="#00000033" stroke-width="1"/></svg><svg width="18" height="18" viewBox="0 0 18 18" style="vertical-align:middle"><circle cx="9" cy="9" r="6.5" fill="#6a2c91" stroke="#00000033" stroke-width="1"/></svg> &nbsp;WiFi network not found</span><br><br><strong>WiFi Configure Button:</strong> Hold during power up and release when LED flashes for AP mode |
| --- | --- |

The full list of color codes is in [LED codes](#led-codes) below.

## LED codes

These codes apply to the **newer board** with the color Status LED. (The original board uses the slow/fast blink patterns shown in [Original board](#original-board-single-color-leds).) Each fault code consists of two color blinks separated by a brief pause.

### Normal Operation
| LED Pattern | Status |
| --- | --- |
| Yellow-Yellow (dim) | Trying to join WiFi at startup |
| Green-Green (dim) | WiFi connected, all systems OK |
| Purple-Purple (dim) | AP mode - join with your phone |

### Hardware Faults (First blink: RED)
| LED Pattern | Code | Description |
| --- | --- | --- |
| Red-Yellow | HDWR01 | Early Bus Activity |
| Red-White | HDWR02 | No Bus Activity |
| Red-Purple | HDWR00 | Unknown Hardware Error |

### WiFi Faults (First blink: BLUE)
| LED Pattern | Code | Description |
| --- | --- | --- |
| Blue-Yellow | WIFI01 | Invalid WiFi Credentials (wrong password) |
| Blue-Purple | WIFI02 | No WiFi Signal (network not found) |
| Blue-Red | WIFI00 | Unknown WiFi Error |

### Configuration Faults (First blink: WHITE)
| LED Pattern | Code | Description |
| --- | --- | --- |
| White-Yellow | CONF01 | Invalid Configuration |
| White-Purple | CONF00 | Unknown Configuration Error |

### Software Faults (First blink: YELLOW)
| LED Pattern | Code | Description |
| --- | --- | --- |
| Yellow-Red | SFTW01 | Drop Through |
| Yellow-White | SFTW02 | Async loop interrupted |
| Yellow-Purple | SFTW00 | Unknown Software Error |

### Other
| LED Pattern | Code | Description |
| --- | --- | --- |
| White-White | DUNO00 | Unknown Error |

**Note:** Multiple faults will be displayed in sequence with a pause (black) between each fault code.

## Disclaimer

Removing classic game chips carries risk. Work with the game powered off but still grounded, discharge static before touching electronics, and double-check that sockets and ICs are fully seated. Incorrect fuse sizes or partially seated components can damage the machine. Warped Pinball provides email support but cannot be liable for damage.

## Supported Games

| Installation picture | WPC version | Titles |
| --- | --- | --- |
| ![Williams/Bally WPC install photo](../../img/wpc/manual/WPC_installed.jpg) | Williams/Bally WPC | Black Rose<br>Bram Stoker's Dracula<br>Creature from the Black Lagoon<br>Demolition Man<br>Doctor Who<br>Fish Tales<br>Funhouse<br>Gilligan's Island<br>Harley-Davidson<br>Hurricane<br>Indiana Jones<br>Judge Dredd<br>Machine: Bride of Pinbot<br>Party Zone<br>Popeye Saves the Earth<br>Star Trek: TNG<br>Terminator 2<br>The Addams Family I/II<br>The Getaway: High Speed II<br>Twilight Zone<br>White Water |
| ![Williams/Bally WPC S install photo](../../img/wpc/manual/WPC_S_installed.jpg) | Williams/Bally WPC-S | Corvette<br>Dirty Harry<br>Indianapolis 500<br>JackBot<br>Johnny Mnemonic<br>No Fear: Dangerous Sports<br>Red and Ted's Road Show<br>The Flintstones<br>The Shadow<br>Theatre of Magic<br>WHO Dunnit<br>World Cup Soccer |
| ![Williams/Bally WPC 95 install photo](../../img/wpc/manual/WPC_95_installed.jpg) | Midway/Williams WPC-95 | Attack from Mars<br>Cactus Canyon<br>Cirqus Voltaire<br>Congo<br>Junk Yard<br>Medieval Madness<br>Monster Bash<br>NBA Fastbreak<br>No Good Gofers<br>Safe Cracker<br>Scared Stiff<br>Tales of the Arabian Nights<br>The Champion Pub |
| ![Williams/Bally WPC-89 RD install photo](../../img/wpc/manual/WPC_RD_installed.jpg) | WPC-89 | Rotten Dog<br>aftermarket<br>Board<br>Installation |
| ![Midway/Williams WPC-95 RD install photo](../../img/wpc/manual/WPC_95_RD_installed.jpg) | WPC-95 | Rotten Dog<br>aftermarket<br>Board<br>Installation |

## Hardware installation

1. Carefully remove the processor (`MC6809`) and place it into the socket on the Vector board according to pin #1 designation. Verify pins are straight and fully seated. Chip locations are identified in these pictures (depending on your game model) <br><br>

![Williams/Bally WPC chip location](../../img/wpc/manual/WPC_chip_location.png)

![Williams/Bally WPC S chip location](../../img/wpc/manual/WPC_S_chip_location.png)

![Williams/Bally WPC 95 chip location](../../img/wpc/manual/WPC_95_chip_location.png)

Throughout the installation pay attention to pin #1 alignment:

![Pin one Photo](../../img/wpc/manual/pin_one.png)

2. To improve mounting and connection reliability, insert the pin-strip headers into each side of the main-board processor socket. Press 3–4 pins at a time until fully seated.

![Pin strip Photo](../../img/wpc/manual/pin_strip.jpg)

3. Place the 40 pin socket into the pin strip headers (on some kit this header is already attached to the circuit board, you can skip this step)


![socket Photo](../../img/wpc/manual/socket.jpg)

4. (Optional) Attach the adhesive standoff to the Vector board with the included plastic screw so it can adhere to a neighboring chip. <br>

![Pin standoff Photo](../../img/wpc/manual/standoff.png)

5. Insert the Vector board into the socket on the main board. Align all pins, press, and confirm each corner is seated. Pay attention to pin #1 alignment throughout this installation.

6. <a id="reset-clip"></a>Clip the white reset wire to the point shown below for your board. This synchronizes Vector's reset with the game's reset on power-up. If the clip is loose or on the wrong point, Vector reports `HDWR01: Early Bus Activity`.

| WPC Clip Location | WPC-S Clip Location |
| :---: | :---: |
| ![WPC Clip](../../img/wpc/manual/WPC_clip.jpg)<br>WPC | ![WPC-S Clip](../../img/wpc/manual/WPC_S_clip.jpg)<br>WPC-S |

| WPC-95 Clip Location | Rotten Dog WPC-89 Clip Location |
| :---: | :---: |
| ![WPC-95 Clip](../../img/wpc/manual/WPC_95_clip.jpg)<br>WPC-95 | ![Rotten Dog WPC-89 Clip](../../img/wpc/manual/WPC_RD_clip.jpg)<br>Rotten Dog WPC-89 |

| Rotten Dog WPC-95 Clip Location |
| :---: |
| ![Rotten Dog WPC-95 Clip](../../img/wpc/manual/WPC_95_RD_clip.jpg)<br>Rotten Dog WPC-95 |

| Victor's WPC Board Clip Location |
| :---: |
| ![Victor's WPC Board Clip](../../img/wpc/manual/WPC_Victor_clip.png)<br>Victor's WPC Board |

**Weebly WPC and PinSound Rocket CPU boards:** These replacement boards need a modification before the reset clip can be attached. See [Appendix: Weebly WPC board modifications](#appendix-weebly-wpc-board-modifications) and [Appendix: PinSound Rocket CPU board modification](#appendix-pinsound-rocket-cpu-board-modification).


After connection the game operates normally while the Vector board provides NVRAM service. Configure WiFi to access advanced scoring, tournament, and other features.

## Connecting to local WiFi
1. Power up the pinball machine; the WiFi status LED should blink fast.
2. On a phone or computer, open WiFi settings and join the **Warped Pinball** network. A no-internet warning is expected.

![Pin setup screen](../../img/wpc/manual/WPC-Installation-manual_select_AP.png)

3. When prompted, tap **Sign In** or open a browser to reach the configuration screen.


![Pin sign in screen](../../img/wpc/manual/WPC-Installation-manual_sign_in_button.png)

4. On the configuration screen:
   - Select your local WiFi **SSID** and enter the password (case sensitive).
   - Choose your **game** from the dropdown (use `GenericWPC` if not listed; incorrect selection can cause erratic behavior).
   - Optionally set an **Admin Password** to protect actions like erasing scores and leaderboards.
   - If Vector previously joined a network, the assigned IP address is shown at the bottom.


![Pin setup screen](../../img/wpc/manual/WPC-Installation-manual_AP_setup_screen.png)

5. Click **Save**. The WiFi status LED will stop blinking. Power-cycle the game to apply settings. On the next boot:
   - Slow blinking indicates the unit is locating the network.
   - Solid LED confirms a successful connection.
   - Slow blinking for several minutes means the join failed—power down, hold the WiFi setup button while powering up, release when the LED blinks fast, and repeat pairing.

**Pro Tip:** To re-enter configuration mode later, hold the WiFi config button during power-up until the LED blinks rapidly.

## IP addresses

Each machine receives an IP address from your router (for example `192.168.1.79`). Access Vector by entering the IP in a browser and save it as a bookmark. Router DHCP assignments can change; the Vector board periodically displays the current IP on the machine display. To keep the same address, log into your router, locate the device, and mark the entry as **static**.


![Pin DMD Photo](../../img/wpc/manual/WPC-Installation-manual_IP_on_DMD.png)

Have a color Pin2DMD?   Use the buttons on the back of the display to set it to **Williams/Bally Mode**.

## Web interface

- **Game name** is shown in the upper left. If it is not correct, check your AP mode configuration.
- **Navigation** is in the upper right.
- Note the 20 position leaderboard — it will fill up as you play new games.

![Pin main web page](../../img/wpc/manual/WPC-Installation-manual_vector_screen_main.png)

- A game in play is shown on the same screen (see below).
- Note the ball in play and scores update as you play.
- Something not looking correct? Check your ROM version. On game bootup the ROM version is generally displayed on the screen — make sure you pick that ROM version when configuring your Warped Pinball board in AP mode. If you have a ROM that isn't supported, please contact us, we add ROMs regularly.

![Pin game in play web page](../../img/wpc/manual/WPC-Installation-manual_vector_screen_game_in_play.png)

- Click on **Players** to see and edit the active players list.
- All players get individual best boards.
- Initials are entered on the left and full name on the right.

![Pin players web page](../../img/wpc/manual/WPC-Installation-manual_vector_screen_players.png)

- The top of the admin page shows several setup options.
- **Tournament mode** just saves all scores to the tournament list (and not your normal leaderboard).
- **Score claim: on machine** will cause all players to enter initials to claim their scores after playing (this also records to the individual best boards).
- If you don't want to enter initials every play, you can try **Score claim: web interface** — here you claim your score on a web browser after you play.
- This game has **Midnight Madness mode** (not all do).
- Then a section of **adjustment profiles** — use the normal coin door buttons to set up a profile, then enter a name and click capture here to save those settings. You can save and restore up to four.
- Normally the display will show the IP address in attract mode; you can turn this off here.

![Pin admin top web page](../../img/wpc/manual/WPC-Installation-manual_vector_screen_admin_top.png)

**Example of score claim on front page (note the section at the bottom of the screen)**

![Example of score claim on front page](../../img/wpc/manual/WPC-Installation-manual_vector_screen_score_claim.png)

- **Software update process:** just check the Yellow button — it will let you know when there is a software update available.
- The button will also show if the update server was unreachable — if so, just look again later.
- **Upload Developer Build** is used for test versions when directed by Warped Pinball staff.
- The remaining button controls are self-explanatory.

![Pin admin bottom web page](../../img/wpc/manual/WPC-Installation-manual_vector_screen_admin_bottom.png)

- Use the WiFi status to determine if you have a strong connection.
- Switch diagnostics are shown in the grid of colors at the end of the admin page.

![Pin admin end web page](../../img/wpc/manual/WPC-Installation-manual_vector_screen_admin_end.png)

**A note about the software update process:** The Yellow button is the preferred method and takes about 2 minutes to complete. The game will automatically reboot at the end of the process. Check the bottom of any page for the currently installed software version (note that each type of game — WPC, System 11, Data East, EM, etc. — has its own version numbers). In case of trouble (unusual), there is an available program to reload the software via USB cable from a computer. See the [instructions here](https://github.com/warped-pinball/trench-coat/blob/main/Trench-Coat-Install-Guide.md).

Watch the [features video](https://youtu.be/eGVe5E9X-2I) and send ideas via [WarpedPinball.com](https://WarpedPinball.com).

<br><br><br>

---

## Appendix: Weebly WPC board modifications

WPC-89 replacement CPU boards from [nvram.weebly.com](https://nvram.weebly.com) need a small modification before Vector will work. The board's reset supervisor (`U10`) has to be replaced, a resistor added, and a wire loop added so Vector's reset clip has something to attach to.

Soldering surface-mount parts carries risk. If you aren't comfortable with SMD rework, have a qualified technician do it. Warped Pinball cannot be liable for damage to your board or game.

**Free parts kit or free rework:** Contact Warped Pinball through [WarpedPinball.com](https://WarpedPinball.com) to receive a free parts kit, or send your board in to be reworked in the Warped Pinball lab at no charge.

### Parts needed

| Qty | Part | Notes |
| :---: | --- | --- |
| 1 | `TLV803EA43DBZR` | Reset supervisor (SOT-23). Replaces the original `U10` (`CN809M`). |
| 1 | 7.5k ohm resistor | Added next to `U10`, as shown below. |
| 1 | Short piece of bare wire | Forms the loop that Vector's reset clip attaches to. |

### Step 1: Locate U10 on the stock board

`U10` (`CN809M`) is just right of the large Williams ASIC, above the `POR` label and next to `B9`, `B10` and `R101`.

![Weebly WPC board, stock U10 location](../../img/wpc/manual/weebly_wpc.jpg)

### Step 2: Make the modification

1. Remove `U10` (`CN809M`) and solder a `TLV803EA43DBZR` in its place.
2. Add the 7.5k ohm resistor in the position shown.
3. Solder a small wire loop for the reset clip, leaving room for the clip to grab it (see the clip location in Step 3).

![Weebly WPC board after modification](../../img/wpc/manual/weebly_wpc_mod.jpg)

Close-up of the wire loop, soldered into the via just above `U10` and below `B10`:

![Close-up of the wire loop soldered into the via above U10 on a Weebly WPC board](../../img/wpc/manual/weebly_wpc_loop_closeup.png)

### Step 3: Install Vector and attach the clip

Install Vector as described in [Hardware installation](#hardware-installation), then attach the white reset clip to the new wire loop. The loop sits just under the edge of the Vector board. If the clip is loose or missing, Vector reports `HDWR01: Early Bus Activity`.

![Vector installed on a modified Weebly WPC board](../../img/wpc/manual/weebly_wpc_installed.jpg)

---

## Appendix: PinSound Rocket CPU board modification

The PinSound Rocket CPU (a WPC-89 / WPC-95 replacement CPU board) needs one small modification before Vector will work. The board has no place for Vector's white reset clip to attach, so a wire loop has to be soldered onto a resistor point just below the Williams ASIC.

Soldering on a CPU board carries risk. If you aren't comfortable with fine-pitch soldering, have a qualified technician do it. Warped Pinball cannot be liable for damage to your board or game.

**Free rework:** Warped Pinball will do this modification for free. Contact Warped Pinball through [WarpedPinball.com](https://WarpedPinball.com) to arrange sending your board in.

### Step 1: Add the wire loop

Solder a short loop of bare wire and secure to board with glue, run a small guage wire to resistor as shown just below the ASIC. The wire should prevent the clip from pulling on the surface mount resistor pad. Leave enough room under the loop for the reset clip to grab it.

![PinSound Rocket CPU board with the wire loop added below the ASIC](../../img/wpc/manual/rocket_cpu_mod.png)

### Step 2: Install Vector and attach the clip

Install Vector as described in [Hardware installation](#hardware-installation), then attach the white reset clip to the new wire loop. If the clip is loose or missing, Vector reports `HDWR01: Early Bus Activity`.
