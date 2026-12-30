# Troubleshooting

**English** | [Deutsch](../de/FEHLERSUCHE.md)

When something does not work or looks different from what you expected: look here for what you see. Setting up is in the [setup guide](SETUP.md), daily use in the [user guide](GUIDE.md).

**Sections:** [ebusd and connection](#ebusd-and-connection) · [Boiler](#boiler) · [Rooms and thermostats](#rooms-and-thermostats) · [Sensors](#sensors) · [None of this fits](#none-of-this-fits)

## ebusd and connection

### No ebusd entities

ebusd is not connected to the adapter or to MQTT, or the name filter lets nothing through.

- Check the adapter setting and the ebusd app's log ([setup, step 2.3](SETUP.md#23-configure-the-ebusd-app)).
- Check that Mosquitto runs and the MQTT integration is set up ([step 2.1](SETUP.md#21-install-the-mqtt-broker)).
- Check the `filter-name` line in `mqtt-hassio.cfg` ([step 2.4](SETUP.md#24-show-the-heating-pump-and-status-number)).

### WP and Statenumber missing

The ebusd name filter does not let them through. Extend the `filter-name` line in `mqtt-hassio.cfg` by `|^wp$|statenumber` and restart ebusd ([step 2.4](SETUP.md#24-show-the-heating-pump-and-status-number)). Both can take a few reads to appear. If the status number is set up but no value arrives for half an hour, Thriftherm says so under Settings → Repairs (*Boiler status number does not arrive*); *Boiler state* stays unknown meanwhile.

### Repair notice “No data from the boiler”

ebusd does not reach the boiler. The most common cause: the eBUS adapter got a new IP address from the router. You often notice it as well because the boiler heats although Thriftherm blocks it.

How an outage goes:

- After two minutes without *ebusd signal* Thriftherm stops sending. *Boiler command* shows *Knob in charge*, and the boiler heats by its knob.
- After ten minutes *No data from the boiler* appears under Settings → Repairs.
- During the outage the eBUS values in Home Assistant stay at their last reading. Only *ebusd signal* tells whether ebusd reaches the boiler.

Fix:

1. Look for "unable to open …" in the ebusd app's log.
2. Correct the adapter's address in the ebusd app.
3. Give the adapter a fixed address in the router, a DHCP reservation ([step 2.3](SETUP.md#23-configure-the-ebusd-app)).

For a push notification, add an automation on *ebusd signal*, for example "off for 5 minutes".

**A typical case:** the router handed out new addresses at night, the eBUS adapter got a different IP, and the Wi-Fi gas meter got the adapter's old one.

- ebusd no longer found the adapter ("unable to open …" in its log). Thriftherm handed the boiler back within minutes, and it heated for over an hour by its own knob.
- ebusd knocked on the gas meter every 5 seconds. The meter kept losing its MQTT connection, and its values showed "unavailable" in Home Assistant.
- All the while Home Assistant kept showing the last stored eBUS values because ebusd keeps its values in the broker. In fact the boiler was heating.

### A Wi-Fi device keeps dropping its connection

The gas meter, for example. It got the eBUS adapter's old address, and ebusd keeps knocking there. Fix as above: correct the address in the ebusd app, give fixed addresses and restart the device.

## Boiler

### The boiler ignores the setpoint

There are two causes:

- **ebusd is not allowed to write.** Add `--accesslevel=*` to the command-line options of the ebusd app and restart the app ([step 2.3](SETUP.md#23-configure-the-ebusd-app)).
- **The knob is set lower than the setpoint.** The knob is the upper limit. Turn it up to your maximum, for example 55 °C ([step 6](SETUP.md#6-at-the-boiler)).

### The boiler does not heat at all

The knob is at the left stop. That is summer mode and blocks heating whatever Thriftherm sends. Turn the knob up.

### The boiler heats although Thriftherm blocks it

Mostly ebusd no longer reaches the boiler, and it heats by its knob. See [No data from the boiler](#repair-notice-no-data-from-the-boiler).

### The boiler cycles, but the farthest radiator stays cold

There are three causes, often together:

- **The pump stops with the burner.** Check the pump mode ([step 6](SETUP.md#6-at-the-boiler)). Why it matters is in the [user guide](GUIDE.md#why-the-pump-mode-matters).
- **The minimum flow is too low.** On a non-condensing boiler set the minimum flow temperature to about 45 °C ([step 4.3](SETUP.md#43-gas-boiler-ebusd-and-gas-meter)).
- **The pump runs on its low speed.** Then much of the water goes through the boiler's bypass instead of the farthest radiator. On Vaillant atmoTEC plus and turboTEC plus the diagnosis code d.19 sets it (second diagnosis level, code 17): the factory value 2 means that when heating the speed follows the part load d.00, below 60 % it runs on the low one; 3 means always the high speed. **Warning:** d.19 is an installer setting. Change it only if you know what you are doing, write down the old value, and read your boiler's installation manual. The high speed draws a little more power and can whistle at nearly closed valves. Thriftherm never writes this value.

### The boiler fires briefly about once an hour

At night too, and with no heating demand. That is the warm start function of the combi boiler: it keeps the hot water exchanger warm, and the display shows a **C**. A room controller on the bus used to suppress it. Thriftherm counts this gas as hot water, not as a burner start of the heating.

How to switch it off:

- **At the boiler:** turn the hot water knob fully to the left, then back to your usual value. The C disappears (confirmed by a user on a Vaillant).
- **In Thriftherm:** switch off *Keep hot water ready* in the options under *Gas boiler (ebusd) and gas meter* ([step 4.3](SETUP.md#43-gas-boiler-ebusd-and-gas-meter)). This suits only a combi boiler without a cylinder, and it only acts with active boiler control.

### Repair notice “Boiler flow above 100 °C”

A boiler must never reach this, whether the reading is real or the sensor is faulty. Thriftherm can neither ask for it nor stop it: it sends 75 °C at most, and in one reported case the flow rose despite a block that was sent. Have a heating engineer check the boiler soon (pump, air, pressure, bypass, flow and return sensors, fault memory, d.60). If it happens again, turn it off and leave it off until it has been checked.

From 90 °C and with the codes S.53 and S.54 (too little water) Thriftherm releases no new heating for half an hour, four hours in a row at most, so that a stuck sensor does not block for good. A release in force stays, frost protection goes first, and with boiler control active the heat pump heats its rooms meanwhile even if the central heating would be cheaper, past a lockout for dear heat too. The notice ends a day after the last reading above 100 °C; until then *Safety state* shows degraded and the heating curve does not learn.

### Does Thriftherm change my hot water temperature?

Not by itself. Thriftherm sends "no value" for the hot water setpoint, and the boiler's knob decides. The exceptions are your own choice: an *Everyday cylinder temperature*, a hot water schedule or legionella protection ([guide](GUIDE.md#hot-water-schedule-and-legionella-protection)), or, with *Keep hot water ready* off, the boiler no longer heats for hot water while no tap is open.

### Repair notice "cylinder not hot enough"

During legionella protection the cylinder did not reach 60 °C. Usually the boiler's hot water knob is set too low: turn it to at least 60 °C, better 65 °C. If it already is, a setting of the boiler may limit the cylinder (Vaillant: d.20), or a lot of water was drawn during the run. Thriftherm tries again every day; the notice goes once a run was hot enough.

If it says "no reading from the cylinder", the sensor gave no value during the run: check that it shows values in Home Assistant and that ebusd does not exclude *StorageTemp*.

### The circulation pump no longer runs

With a hot water cylinder and a circulation line, the room controller often switched the circulation pump on a schedule. Once the controller is off the bus nobody switches it, and Thriftherm does not take this over, not with a hot water schedule either: that only concerns loading the cylinder. Create a schedule helper in Home Assistant and switch the pump with an automation through ebusd, if your boiler has a writable message for it (search with `ebusctl find -w` in ebusd). If there is none, ask in the [ebusd discussions](https://github.com/john30/ebusd/discussions); send a raw telegram (`--enablehex`) only when it is confirmed for your model.

### Home Assistant crashed or is off

The boiler falls back to its knob within 9 to 16 minutes. The thermostats keep their last target.

A boiler through entities (preview) is different: if Home Assistant crashes or loses power, the last state stays, a blocked heating included ([step 4.3a](SETUP.md#43a-a-boiler-without-ebusd-through-entities-preview)).

## Rooms and thermostats

### A room is cold, but the boiler is blocked

A window is open, or the room's thermostat is switched off. Close the window or switch the thermostat back to *heat*.

A [silent radiator thermostat](GUIDE.md#silent-thermostats) (setpoint not answered for half an hour, unavailable for half an hour, or six hours without a report) does not call for heat either. A repair notice appears for it. Look at its *Last seen* in Zigbee2MQTT or ZHA; with ZHA it counts as a report as well.

### A room is at 15 °C

It is in away mode, and 15 °C is the away temperature. Frost protection (7 °C) is a separate, lower limit.

### I turned the thermostat, and it does not change back

A change by hand becomes a temporary override, for 120 minutes by default. End it with the button *Back to automatic* or the action `thriftherm.clear_override`. More in the [user guide, changes by hand](GUIDE.md#changes-by-hand).

### Overrides although nobody touched the thermostat

Mostly a late radio echo: Better Thermostat rewrites the setpoint every few seconds, and takes a late reply over Zigbee for a turn of the knob. The **echo filter** catches this (Options → *Control parameters*, section *Releases*, on by default; [how it works](HOW_IT_WORKS.md#echo-filter)). Check that it is on. The room's *Thermostat plan* sensor shows when an echo was last ignored.

If they come at the same times every day, the thermostat follows a weekly programme of its own (Homematic IP in automatic mode, for example). Set it to manual or switch the programme off; Thriftherm runs the schedule ([schedule](GUIDE.md#schedules)).

### A room takes very long after you turn it up

The heating curve is made to hold temperatures, not to heat up fast. How fast it is to go is set with the *heat-up speed* under *Gas boiler (ebusd) and gas meter* ([user guide, heat-up speed](GUIDE.md#heat-up-speed)). More speed burns more gas.

### A room stays a few tenths below its target

The card then shows *Counts as reached, heats again below …*. When a room has heated for an hour, is at most 0.3 degrees below its target and hardly rises any more, it counts as reached: otherwise the boiler would cycle for hours over the last tenths. It calls again once it is 0.5 degrees below its target or the target changes. *Quick heat-up* is exempt from this rule.

If a room often falls a little short, the flow is usually too low. Set a *heat-up speed* (e.g. 1 degree per hour): Thriftherm then raises the flow while the room rises too slowly and remembers what it needs. That burns a little more gas.

### A valve driven directly does not take the room temperature

On the Sonoff TRVZB and others the *sensor selection* (`temperature_sensor_select`) is often disabled in Home Assistant without anyone having set it so. Thriftherm then cannot put it on the room, and the valve goes by its own sensor with an offset. Thriftherm reports it with the notice *valve entities switched off*. Enable the entity under Settings → Devices → the valve → Entities; the notice then goes away by itself.

### A room stays just below its target, the valve stays shut

Many valves open only some way below their setpoint. On the Sonoff TRVZB the setting is called *temperature accuracy* (`temperature_accuracy`, often −1 out of the box): the valve opens only 1 degree below its setpoint and says "idle" until then. A room for 20 °C then swings between 19 and 20 °C.

- **Valves driven directly, or a valve as the room's thermostat:** Thriftherm finds the setting (`temperature_accuracy`, `hysteresis`), puts the larger of the lead and the threshold on the setpoint while the room calls for the boiler and is not held back by the valve's "idle".
- **A finer setting always helps:** set the accuracy at the valve to −0.4 or −0.2 (steps of 0.2 on the TRVZB). The valve then opens earlier, behind Better Thermostat as well.
- **Behind Better Thermostat** BT adjusts the setpoint itself; there the finer setting at the valve is what helps most. Thriftherm shows the notice *valve opens late* for it, which goes away by itself once the threshold is 0.5 degrees or finer.

### A room does not reach its target although the correction is at its limit

The *Learning state* then shows *Heating curve correction at its limit*, and in the attribute `curve_by_load` this room's line stands at about 10 degrees. So Thriftherm has raised the flow for it as far as it may. Usually the radiator is too small for the room, a narrow towel radiator in a bathroom with an outside wall, say. More flow does little for such a room.

First check that the valve opens fully and the radiator is bled. If it stays that way, set the room's target a little lower or replace the radiator with a bigger one. The correction never goes beyond the 10 degrees, and the higher flow while the room calls costs only a little gas.

### The learning state shows “Waiting for a heating run”

That is no fault. Thriftherm learns only while the boiler fires or cycles for the heating and the boiler control is *Active*; without an outdoor temperature the heating curve learns nothing. The attribute *Paused because* gives the exact reason. How long learning takes overall: [user guide, how long learning takes](GUIDE.md#how-long-learning-takes).

### A room's heat-up rate stays at its starting value

A room learns its heat-up rate from periods in which it rises by at least 0.5 degrees over at least 30 minutes, with the window closed. A room without a setback only swings by a tenth or two and therefore never learns it; it stays at the *Default heat-up rate*. That does no harm, it only affects how early it pre-heats.

### A thermostat does not accept setpoints

The thermostat hangs. Take the battery out and put it back, and update its firmware.

## Sensors

### Waiting for room data after a restart

Right after a restart *Boiler command* shows *Waiting for room data*. Thriftherm waits for the room sensors, and up to five minutes is normal.

### Temperature trend is empty after a restart

The trend needs about 30 minutes of readings. On a new installation the sensor is disabled until you enable it ([user guide, dashboard sensors](GUIDE.md#dashboard-sensors-worth-knowing)).

### Flow and return change only every few minutes

That is normal: ebusd polls the boiler's values in turn. For the control Thriftherm fetches its values itself once a minute, with a gas meter while gas burns, without one all the time. If you want fresher values in a dashboard, trim ebusd's poll list: [Poll fewer ebusd values](EBUSD.md).

### The Thriftherm card is missing ("Custom element doesn't exist")

The dashboard shows *Custom element not found: thriftherm-card* or *Custom element doesn't exist*. Thriftherm adds the card as a dashboard resource itself at start: *Settings → Dashboards → ⋮ → Resources* shows `/thriftherm/thriftherm-card.js?v=…` as a JavaScript module. So every dashboard loads it before it draws its cards. An entry for the same file you added by hand is taken over instead of adding a second one. When Thriftherm is removed, the entry goes as well.

If your installation keeps its resources in YAML (`lovelace: resource_mode: yaml`), Thriftherm cannot add anything there and loads the card on every page as before. That is not always reliable, so add the resource yourself then:

```yaml
lovelace:
  resources:
    - url: /thriftherm/thriftherm-card.js
      type: module
```

If the card is still missing, the browser usually shows a start page from before the installation or the update. Home Assistant keeps this page in the browser, so a plain reload often does not help.

1. Hard-reload the page: Cmd+Shift+R (Mac) or Ctrl+Shift+R.
2. If that does not help: clear the browser's site data for your Home Assistant address and log in again. In the app: *Settings → Companion app → Reset frontend cache*.
3. If that does not help either: reload Thriftherm (*Settings → Devices & services → Thriftherm → ⋮ → Reload*) or restart Home Assistant. Thriftherm registers the card again then.

## None of this fits

- What a repair notice means and what to do is in the [user guide, repairs](GUIDE.md#repairs).
- The *Decision reason* sensor says in plain words why Thriftherm does what it does.
- For a bug report: Settings → Devices & services → Thriftherm → ⋮ → *Download diagnostics*. The file holds configuration, current state and learned values; only the people whose arrival ends away mode are left out. Look through it before posting it and attach it to an [issue](https://github.com/alpha-uniform/thriftherm/issues).
