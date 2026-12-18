<div style="display: flex; justify-content: space-between; align-items: center; gap: 1rem;">
  <h1 style="margin: 0;">Vector Whitestar WiFi Module Quick Start</h1>
  <button onclick="window.print()" style="white-space: nowrap;">
    <span aria-hidden="true">🖨️</span> Print This Guide
  </button>
</div>

This is the quick start guide. If you have never installed a WiFi board from Warped Pinball, we encourage you to read the [full manual](manual.md) first. You can also check out installation videos on YouTube and at [WarpedPinball.com](https://WarpedPinball.com/#resources).

## Disclaimer

Removing classic game chips carries risk. Damage is possible and is not the responsibility of Warped Pinball. If you are unfamiliar with reseating chips, ask someone experienced to assist.

## Interface button and LEDs

| ![Vector Whitestar board with the WiFi button and Status LED](../../img/whitestar/ws_led_panel_board.png) | <strong>Status LED:</strong><br><span style="white-space:nowrap"><svg width="18" height="18" viewBox="0 0 18 18" style="vertical-align:middle"><g stroke="#f5d90a" stroke-width="1.6" stroke-linecap="round"><line x1="13.5" y1="9.0" x2="17.0" y2="9.0"/><line x1="9.0" y1="13.5" x2="9.0" y2="17.0"/><line x1="4.5" y1="9.0" x2="1.0" y2="9.0"/><line x1="9.0" y1="4.5" x2="9.0" y2="1.0"/></g><circle cx="9" cy="9" r="3.2" fill="#f5d90a"/></svg><svg width="18" height="18" viewBox="0 0 18 18" style="vertical-align:middle"><g stroke="#f5d90a" stroke-width="1.6" stroke-linecap="round"><line x1="13.5" y1="9.0" x2="17.0" y2="9.0"/><line x1="12.2" y1="12.2" x2="14.7" y2="14.7"/><line x1="9.0" y1="13.5" x2="9.0" y2="17.0"/><line x1="5.8" y1="12.2" x2="3.3" y2="14.7"/><line x1="4.5" y1="9.0" x2="1.0" y2="9.0"/><line x1="5.8" y1="5.8" x2="3.3" y2="3.3"/><line x1="9.0" y1="4.5" x2="9.0" y2="1.0"/><line x1="12.2" y1="5.8" x2="14.7" y2="3.3"/></g><circle cx="9" cy="9" r="3.2" fill="#f5d90a"/></svg> &nbsp;Trying to join WiFi</span><br><span style="white-space:nowrap"><svg width="18" height="18" viewBox="0 0 18 18" style="vertical-align:middle"><g stroke="#2fae4a" stroke-width="1.6" stroke-linecap="round"><line x1="13.5" y1="9.0" x2="17.0" y2="9.0"/><line x1="9.0" y1="13.5" x2="9.0" y2="17.0"/><line x1="4.5" y1="9.0" x2="1.0" y2="9.0"/><line x1="9.0" y1="4.5" x2="9.0" y2="1.0"/></g><circle cx="9" cy="9" r="3.2" fill="#2fae4a"/></svg><svg width="18" height="18" viewBox="0 0 18 18" style="vertical-align:middle"><g stroke="#2fae4a" stroke-width="1.6" stroke-linecap="round"><line x1="13.5" y1="9.0" x2="17.0" y2="9.0"/><line x1="12.2" y1="12.2" x2="14.7" y2="14.7"/><line x1="9.0" y1="13.5" x2="9.0" y2="17.0"/><line x1="5.8" y1="12.2" x2="3.3" y2="14.7"/><line x1="4.5" y1="9.0" x2="1.0" y2="9.0"/><line x1="5.8" y1="5.8" x2="3.3" y2="3.3"/><line x1="9.0" y1="4.5" x2="9.0" y2="1.0"/><line x1="12.2" y1="5.8" x2="14.7" y2="3.3"/></g><circle cx="9" cy="9" r="3.2" fill="#2fae4a"/></svg> &nbsp;WiFi joined, all OK</span><br><span style="white-space:nowrap"><svg width="18" height="18" viewBox="0 0 18 18" style="vertical-align:middle"><g stroke="#6a2c91" stroke-width="1.6" stroke-linecap="round"><line x1="13.5" y1="9.0" x2="17.0" y2="9.0"/><line x1="9.0" y1="13.5" x2="9.0" y2="17.0"/><line x1="4.5" y1="9.0" x2="1.0" y2="9.0"/><line x1="9.0" y1="4.5" x2="9.0" y2="1.0"/></g><circle cx="9" cy="9" r="3.2" fill="#6a2c91"/></svg><svg width="18" height="18" viewBox="0 0 18 18" style="vertical-align:middle"><g stroke="#6a2c91" stroke-width="1.6" stroke-linecap="round"><line x1="13.5" y1="9.0" x2="17.0" y2="9.0"/><line x1="12.2" y1="12.2" x2="14.7" y2="14.7"/><line x1="9.0" y1="13.5" x2="9.0" y2="17.0"/><line x1="5.8" y1="12.2" x2="3.3" y2="14.7"/><line x1="4.5" y1="9.0" x2="1.0" y2="9.0"/><line x1="5.8" y1="5.8" x2="3.3" y2="3.3"/><line x1="9.0" y1="4.5" x2="9.0" y2="1.0"/><line x1="12.2" y1="5.8" x2="14.7" y2="3.3"/></g><circle cx="9" cy="9" r="3.2" fill="#6a2c91"/></svg> &nbsp;AP mode: join with your phone</span><br><br><span style="white-space:nowrap"><svg width="18" height="18" viewBox="0 0 18 18" style="vertical-align:middle"><circle cx="9" cy="9" r="6.5" fill="#d7262b" stroke="#00000033" stroke-width="1"/></svg><svg width="18" height="18" viewBox="0 0 18 18" style="vertical-align:middle"><circle cx="9" cy="9" r="6.5" fill="#f5d90a" stroke="#00000033" stroke-width="1"/></svg> &nbsp;Hardware installation issue</span><br><span style="white-space:nowrap"><svg width="18" height="18" viewBox="0 0 18 18" style="vertical-align:middle"><circle cx="9" cy="9" r="6.5" fill="#283a8f" stroke="#00000033" stroke-width="1"/></svg><svg width="18" height="18" viewBox="0 0 18 18" style="vertical-align:middle"><circle cx="9" cy="9" r="6.5" fill="#f5d90a" stroke="#00000033" stroke-width="1"/></svg> &nbsp;WiFi password wrong</span><br><span style="white-space:nowrap"><svg width="18" height="18" viewBox="0 0 18 18" style="vertical-align:middle"><circle cx="9" cy="9" r="6.5" fill="#283a8f" stroke="#00000033" stroke-width="1"/></svg><svg width="18" height="18" viewBox="0 0 18 18" style="vertical-align:middle"><circle cx="9" cy="9" r="6.5" fill="#6a2c91" stroke="#00000033" stroke-width="1"/></svg> &nbsp;WiFi network not found</span><br><br><strong>WiFi Button:</strong> hold during power-up and release when the LED flashes to enter AP (setup) mode.<br><br><em>Find more codes in the <a href="../manual/#led-codes">full manual</a>.</em> |
| --- | --- |

## Hardware installation

1. **Power off your game.** Your Vector board from Warped Pinball installs in the socket where your game's main processor is now. Carefully remove the processor (`68B09E`) from the main board, leaving the empty socket shown in Figure 1. Place it into the 40-pin socket on the Vector WiFi board. Pay attention to pin 1 and inspect for bent pins.

    ![Figure 1: empty processor socket on the Whitestar main board](../../img/whitestar/ws_fig1_processor_socket.jpg)

2. Place two individual pin strips into each side of the processor socket on your main board (Figure 2). Push on the top of each pin firmly with your thumb so they are fully seated.

    ![Figure 2: pin strips](../../img/whitestar/ws_fig2_pin_strips.png)

3. Line up the pins on the back of Vector with the pin strips and gently press it in place (Figure 3). The processor should face the same way it did on the original board. This should not take too much force.

    ![Figure 3: Vector installed](../../img/whitestar/ws_fig3_installed.jpg)

4. Finally, install the two plastic screws and hex standoffs in the two mounting holes on the Vector board, marked in red in Figure 4. There is no adhesive to peel; the standoffs keep the Vector board from being pushed down.

    ![Figure 4: standoff mounting holes marked in red](../../img/whitestar/ws_fig4_standoffs.jpg)

## Online setup

When installation is done, power on the game and use a phone to connect to the **WarpedPinball** WiFi network. There you can complete the setup of your game and get it connected to your WiFi. Select your game and ROM version (not listed? pick **GenericWS** and email [sales@warpedpinball.com](mailto:sales@warpedpinball.com); we can help!). Click **Save** and the game reboots automatically to complete setup. Then connect with other linked Warped Pinball products or type the IP address shown on the display into any web browser.

## Supported games

*Sega and Stern Whitestar games*

Apollo 13 · Austin Powers · Dale Jr. · Elvis · Godzilla · GoldenEye · Grand Prix · Harley-Davidson · High Roller Casino · ID4: Independence Day · The Lord of the Rings · Lost in Space · The Lost World: Jurassic Park · Monopoly · NASCAR · NFL · Playboy · Ripley's Believe It or Not! · RollerCoaster Tycoon · Sharkey's Shootout · The Simpsons Pinball Party · The Sopranos · South Park · Space Jam · Star Wars Trilogy · Starship Troopers · Striker Xtreme · Terminator 3 · Twister · Viper Night Drivin' · The X-Files

ROM version not listed? Pick **GenericWS** and email [sales@warpedpinball.com](mailto:sales@warpedpinball.com); we can help!
