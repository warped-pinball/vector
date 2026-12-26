<div style="display: flex; justify-content: space-between; align-items: center; gap: 1rem;">
  <h1 style="margin: 0;">Whitestar Vector Installation and Use Manual</h1>
  <button onclick="window.print()" style="white-space: nowrap;">
    <span aria-hidden="true">🖨️</span> Print This Guide
  </button>
</div>



How the Vector board installs, what the LEDs mean, and how to bring a Sega or Stern Whitestar machine online.

## Table of contents

- [How it works](#how-it-works)
- [LED codes](#led-codes)
- [Disclaimer](#disclaimer)
- [Supported games](#supported-games)
- [Hardware installation](#hardware-installation)
- [Connecting to local WiFi](#connecting-to-local-wifi)
- [IP addresses](#ip-addresses)
- [Web interface](#web-interface)

## How it works

Vector sits between the processor chip and the game's main board so it can act like the RAM chip where settings are stored. Gameplay continues unchanged. The same ROM runs on the same processor. Vector stores RAM values in on-board permanent memory. Installation requires no permanent modification or soldering.

<!-- Two-column layout using a Markdown table -->

| ![Whitestar Vector board with the Status LED and WiFi Configure Button](../../img/whitestar/ws_led_panel_board.png) | <strong>Status LED:</strong><br><span style="white-space:nowrap"><svg width="18" height="18" viewBox="0 0 18 18" style="vertical-align:middle"><g stroke="#f5d90a" stroke-width="1.6" stroke-linecap="round"><line x1="13.5" y1="9.0" x2="17.0" y2="9.0"/><line x1="9.0" y1="13.5" x2="9.0" y2="17.0"/><line x1="4.5" y1="9.0" x2="1.0" y2="9.0"/><line x1="9.0" y1="4.5" x2="9.0" y2="1.0"/></g><circle cx="9" cy="9" r="3.2" fill="#f5d90a"/></svg><svg width="18" height="18" viewBox="0 0 18 18" style="vertical-align:middle"><g stroke="#f5d90a" stroke-width="1.6" stroke-linecap="round"><line x1="13.5" y1="9.0" x2="17.0" y2="9.0"/><line x1="12.2" y1="12.2" x2="14.7" y2="14.7"/><line x1="9.0" y1="13.5" x2="9.0" y2="17.0"/><line x1="5.8" y1="12.2" x2="3.3" y2="14.7"/><line x1="4.5" y1="9.0" x2="1.0" y2="9.0"/><line x1="5.8" y1="5.8" x2="3.3" y2="3.3"/><line x1="9.0" y1="4.5" x2="9.0" y2="1.0"/><line x1="12.2" y1="5.8" x2="14.7" y2="3.3"/></g><circle cx="9" cy="9" r="3.2" fill="#f5d90a"/></svg> &nbsp;Trying to join WiFi</span><br><span style="white-space:nowrap"><svg width="18" height="18" viewBox="0 0 18 18" style="vertical-align:middle"><g stroke="#2fae4a" stroke-width="1.6" stroke-linecap="round"><line x1="13.5" y1="9.0" x2="17.0" y2="9.0"/><line x1="9.0" y1="13.5" x2="9.0" y2="17.0"/><line x1="4.5" y1="9.0" x2="1.0" y2="9.0"/><line x1="9.0" y1="4.5" x2="9.0" y2="1.0"/></g><circle cx="9" cy="9" r="3.2" fill="#2fae4a"/></svg><svg width="18" height="18" viewBox="0 0 18 18" style="vertical-align:middle"><g stroke="#2fae4a" stroke-width="1.6" stroke-linecap="round"><line x1="13.5" y1="9.0" x2="17.0" y2="9.0"/><line x1="12.2" y1="12.2" x2="14.7" y2="14.7"/><line x1="9.0" y1="13.5" x2="9.0" y2="17.0"/><line x1="5.8" y1="12.2" x2="3.3" y2="14.7"/><line x1="4.5" y1="9.0" x2="1.0" y2="9.0"/><line x1="5.8" y1="5.8" x2="3.3" y2="3.3"/><line x1="9.0" y1="4.5" x2="9.0" y2="1.0"/><line x1="12.2" y1="5.8" x2="14.7" y2="3.3"/></g><circle cx="9" cy="9" r="3.2" fill="#2fae4a"/></svg> &nbsp;WiFi joined, all OK</span><br><span style="white-space:nowrap"><svg width="18" height="18" viewBox="0 0 18 18" style="vertical-align:middle"><g stroke="#6a2c91" stroke-width="1.6" stroke-linecap="round"><line x1="13.5" y1="9.0" x2="17.0" y2="9.0"/><line x1="9.0" y1="13.5" x2="9.0" y2="17.0"/><line x1="4.5" y1="9.0" x2="1.0" y2="9.0"/><line x1="9.0" y1="4.5" x2="9.0" y2="1.0"/></g><circle cx="9" cy="9" r="3.2" fill="#6a2c91"/></svg><svg width="18" height="18" viewBox="0 0 18 18" style="vertical-align:middle"><g stroke="#6a2c91" stroke-width="1.6" stroke-linecap="round"><line x1="13.5" y1="9.0" x2="17.0" y2="9.0"/><line x1="12.2" y1="12.2" x2="14.7" y2="14.7"/><line x1="9.0" y1="13.5" x2="9.0" y2="17.0"/><line x1="5.8" y1="12.2" x2="3.3" y2="14.7"/><line x1="4.5" y1="9.0" x2="1.0" y2="9.0"/><line x1="5.8" y1="5.8" x2="3.3" y2="3.3"/><line x1="9.0" y1="4.5" x2="9.0" y2="1.0"/><line x1="12.2" y1="5.8" x2="14.7" y2="3.3"/></g><circle cx="9" cy="9" r="3.2" fill="#6a2c91"/></svg> &nbsp;AP mode: join with your phone</span><br><br><span style="white-space:nowrap"><svg width="18" height="18" viewBox="0 0 18 18" style="vertical-align:middle"><circle cx="9" cy="9" r="6.5" fill="#d7262b" stroke="#00000033" stroke-width="1"/></svg><svg width="18" height="18" viewBox="0 0 18 18" style="vertical-align:middle"><circle cx="9" cy="9" r="6.5" fill="#f5d90a" stroke="#00000033" stroke-width="1"/></svg> &nbsp;Hardware installation issue</span><br><span style="white-space:nowrap"><svg width="18" height="18" viewBox="0 0 18 18" style="vertical-align:middle"><circle cx="9" cy="9" r="6.5" fill="#283a8f" stroke="#00000033" stroke-width="1"/></svg><svg width="18" height="18" viewBox="0 0 18 18" style="vertical-align:middle"><circle cx="9" cy="9" r="6.5" fill="#f5d90a" stroke="#00000033" stroke-width="1"/></svg> &nbsp;WiFi password wrong</span><br><span style="white-space:nowrap"><svg width="18" height="18" viewBox="0 0 18 18" style="vertical-align:middle"><circle cx="9" cy="9" r="6.5" fill="#283a8f" stroke="#00000033" stroke-width="1"/></svg><svg width="18" height="18" viewBox="0 0 18 18" style="vertical-align:middle"><circle cx="9" cy="9" r="6.5" fill="#6a2c91" stroke="#00000033" stroke-width="1"/></svg> &nbsp;WiFi network not found</span><br><br><strong>WiFi Configure Button:</strong> Hold during power up and release when LED flashes for AP mode |
| --- | --- |

## LED codes

The Status LED uses color combinations to indicate system status and faults. Each fault code consists of two color blinks separated by a brief pause.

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
| Yellow-Purple | SFWR00 | Unknown Software Error |

### Other
| LED Pattern | Code | Description |
| --- | --- | --- |
| White | DUNO00 | Unknown Error |

**Note:** Multiple faults will be displayed in sequence with a pause (black) between each fault code.

## Disclaimer

Removing classic game chips carries risk. Work with the game powered off but still grounded, discharge static before touching electronics, and double-check that sockets and ICs are fully seated. Incorrect fuse sizes or partially seated components can damage the machine. Warped Pinball provides email support but cannot be liable for damage.

## Supported games

| Installation picture | System | Titles |
| --- | --- | --- |
| ![Whitestar install photo](../../img/whitestar/ws_fig3_installed.jpg) | Sega / Stern Whitestar | Apollo 13<br>Austin Powers<br>Dale Jr.<br>Elvis<br>Godzilla<br>GoldenEye<br>Grand Prix<br>Harley-Davidson<br>High Roller Casino<br>ID4: Independence Day<br>The Lord of the Rings<br>Lost in Space<br>The Lost World: Jurassic Park<br>Monopoly<br>NASCAR<br>NFL<br>Playboy<br>Ripley's Believe It or Not!<br>RollerCoaster Tycoon<br>Sharkey's Shootout<br>The Simpsons Pinball Party<br>The Sopranos<br>South Park<br>Space Jam<br>Star Wars Trilogy<br>Starship Troopers<br>Striker Xtreme<br>Terminator 3<br>Twister<br>Viper Night Drivin'<br>The X-Files |

## Hardware installation

1. **Power off your game.** Carefully remove the processor (`68B09E`) from the main board and place it into the 40-pin socket on the Vector board according to pin #1 designation. Verify pins are straight and fully seated. The processor is circled in red in this picture of the CPU/Sound board: <br><br>

![Whitestar CPU/Sound board with the processor circled](../../img/whitestar/ws_fig0_processor_location.png)

Here is the same socket close up, shown empty with the processor removed:

![Whitestar processor socket location](../../img/whitestar/ws_fig1_processor_socket.jpg)

Throughout the installation pay attention to pin #1 alignment.

2. To improve mounting and connection reliability, insert the two pin-strip headers into each side of the main-board processor socket. Push on the top of each pin firmly with your thumb so they are fully seated.

![Pin strip photo](../../img/whitestar/ws_fig2_pin_strips.png)

3. Line up the pins on the back of the Vector board with the pin strips and gently press it in place. The processor should face the same way it did on the original board. This should not take much force; confirm each corner is seated.

![Vector installed photo](../../img/whitestar/ws_fig3_installed.jpg)

4. Install the two plastic screws and hex standoffs in the two mounting holes on the Vector board, marked in red below. There is no adhesive to peel; the standoffs rest on the main board and keep the Vector board from being pushed down.

![Standoff locations photo](../../img/whitestar/ws_fig4_standoffs.jpg)

After connection the game operates normally while the Vector board provides NVRAM service. Configure WiFi to access advanced scoring, tournament, and other features.

## Connecting to local WiFi

1. Power up the pinball machine; the WiFi status LED will start Yellow then flash Purple.
2. On a phone or computer, open WiFi settings and join the **Warped Pinball** network. A no-internet warning is expected.

![Select AP screen](../../img/wpc/manual/WPC-Installation-manual_select_AP.png)

3. When prompted, tap **Sign In** or open a browser to reach the configuration screen.


![Sign in screen](../../img/wpc/manual/WPC-Installation-manual_sign_in_button.png)

4. On the configuration screen:
   - Select your local WiFi **SSID** and enter the password (case sensitive).
   - Choose your **game** and ROM version from the dropdown (use `GenericWS` if not listed and email [sales@warpedpinball.com](mailto:sales@warpedpinball.com); incorrect selection can cause erratic behavior).
   - Set an **Admin Password** to protect actions like erasing scores and leaderboards.
   - If Vector previously joined a network, the assigned IP address is shown at the bottom.


![Setup screen](../../img/wpc/manual/WPC-Installation-manual_AP_setup_screen.png)

5. Click **Save**. The game reboots automatically to apply the settings. As it starts up:
   - Yellow blinking indicates the unit is locating the network.
   - Green blinking LED confirms a successful connection.
   - Check the LED table above for all fault codes.  If WiFi join fails power down, hold the WiFi setup button while powering up, release when the LED blinks purple, and repeat pairing.

**Pro Tip:** To re-enter configuration mode later, hold the WiFi config button during power-up and release when the LED blinks rapidly.

## IP addresses

Each machine receives an IP address from your router (for example `192.168.1.79`). Access Vector by entering the IP in a browser and save it as a bookmark. Router DHCP assignments can change; the Vector board periodically displays the current IP on the machine display. To keep the same address, log into your router, locate the device, and mark the entry as **static**.

Whitestar games show the IP address as a custom message during attract mode. How often it appears depends on the game's attract mode sequence, so you may need to watch through a full attract cycle to see it.

## Web interface

The screenshots below were taken on a Data East game; the Whitestar pages have the same layout.

- **Game name** is shown in the upper left. If it is not correct, check your AP mode configuration.
- **Navigation** is in the upper right.
- Note the 20 position leaderboard — it will fill up as you play new games.

![Main web page](../../img/data_east/DE_main.png)

- A game in play is shown on the same screen (see below).
- Note the ball in play and scores update as you play.
- Something not looking correct? Check your ROM version. On game bootup the ROM version is generally displayed on the screen — make sure you pick that ROM version when configuring your Warped Pinball board in AP mode. If you have a ROM that isn't supported, please contact us, we add ROMs regularly.

![Game in play web page](../../img/data_east/DE_inplay.png)

- Click on **Players** to see and edit the active players list.
- All players get individual best boards.
- Initials are entered on the left and full name on the right.

![Players web page](../../img/data_east/DE_players.png)

- The top of the admin page shows several setup options.
- **Tournament mode** just saves all scores to the tournament list (and not your normal leaderboard).
- **Score claim: on machine** will cause all players to enter initials to claim their scores after playing (this also records to the individual best boards).
- If you don't want to enter initials every play, you can try **Score claim: web interface** — here you claim your score on a web browser after you play.
- Then a section of **adjustment profiles** — use the normal coin door buttons to set up a profile, then enter a name and click capture here to save those settings. You can save and restore up to four.
- Normally the display will show the IP address in attract mode; you can turn this off here.

![Admin top web page](../../img/data_east/DE_admin_top.png)

- **Software update process:** just check the update button — it will let you know when there is a software update available.
- The button will also show if the update server was unreachable — if so, just look again later.
- **Upload Developer Build** is used for test versions when directed by Warped Pinball staff.
- The remaining button controls are self-explanatory.

![Admin bottom web page](../../img/data_east/EL_admin_bottom.png)

- Use the WiFi status to determine if you have a strong connection.
- **Switch diagnostics:** the admin page lists switches the game reports as not working. Each label shows the switch number, name and state (for example "Sw 25 Spinner - working again"). After a repair, click **Refresh**; a fixed switch turns green once the game sees it working again.

**A note about the software update process:** The update button is the preferred method and takes about 2 minutes to complete. The game will automatically reboot at the end of the process. Check the bottom of any page for the currently installed software version (note that each type of game — WPC, System 11, Data East, Whitestar, EM, etc. — has its own version numbers). In case of trouble (unusual), there is an available program to reload the software via USB cable from a computer. See the [instructions here](https://github.com/warped-pinball/trench-coat/blob/main/Trench-Coat-Install-Guide.md).

Watch the [features video](https://youtu.be/eGVe5E9X-2I) and send ideas via [WarpedPinball.com](https://WarpedPinball.com).
