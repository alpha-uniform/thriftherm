# How Thriftherm works

**English** | [Deutsch](../de/FUNKTIONSWEISE.md)

For day-to-day use the [user guide](GUIDE.md) is enough. This page shows how Thriftherm decides internally. Terms are explained in the [user guide, terms](GUIDE.md#terms).

The numbers come from the code. "By default" means you can change it in the options. All other values are fixed.

**Contents**

- [Away and planned return](#away-and-planned-return)
- [Changes by hand](#changes-by-hand)
- [Pre-heating](#pre-heating)
- [Boiler control](#boiler-control)
- [Heat-up speed](#heat-up-speed)
- [Learning](#learning), with [How long learning takes](#how-long-learning-takes)
- [Heat pump](#heat-pump)

## Away and planned return

How to use it, choosing *Away* again included, is in the [user guide](GUIDE.md#away-with-and-without-a-return). Here are the rules by which *Planned return* reads what you enter.

- **The date first:** while nothing is planned, the time field takes nothing.
- **A date alone is a placeholder:** until a time is picked, the return stands at 23:59 of the chosen day for the moment, today as on any later day. Another date takes the provisional 23:59 along. A provisional return does not pre-heat. Only the time you pick next counts, and the rooms are pre-heated for that. If you pick none, away still ends at 23:59.
- **Changing the date when a time is already planned:** the new date keeps the planned time and counts at once. If you pick today and that time has already passed, it shows the provisional 23:59 again.
- **What is refused**, each with a message: a time of today that has already passed, a past day and, once it is past 23:59, today's date alone. The exception: 00:00 in the minute after a return is reached becomes the 23:59 placeholder while 23:59 is still ahead.
- **Really back at 23:59:** while the provisional 23:59 is shown, the time field sends nothing for 23:59 because nothing changes. A 23:59 that arrives anyway (say through `datetime.set_value`) stays provisional. So pick another minute first, e.g. 23:58. Pick 23:59 only once 23:58 shows and the attribute *Provisional* is `false`. Or use `thriftherm.set_away` with `return_time`, which sets date and time in one step.

### Browser in another time zone

Both fields show and work in the browser's time zone, so date and time count in browser time. Examples with Home Assistant in Berlin:

- **While nothing is planned,** the date step sends the browser's midnight. In Home Assistant that is another time of day: London 01:00; east of Home Assistant on the day before, Helsinki 23:00, Tokyo 17:00, 16:00 in winter. That is no placeholder then but a real time. If it has passed, as it mostly has for today, it is refused. Otherwise it counts as a return at that hour, with pre-heating.
- **With a return planned,** a time picked in the time field counts in browser time: 12:00 picked in London is 13:00 in Berlin. The day can shift too. East of Home Assistant the provisional 23:59 already shows as the next day (Helsinki: 00:59), so a time picked then lands a day later. West of it this can hit returns shortly after midnight (3 October 00:30, moved to 5 October in London: 6 October 00:30).
- **Summer and winter time:** if the browser and Home Assistant do not change on the same day, say a browser in the US or in a zone without summer time such as Dubai, a date step alone across a change can move the time by an hour. A provisional return then becomes real, and the rooms pre-heat for it (provisional 26 October 23:59, moved to 3 November in New York: 4 November 00:59).

So after each entry check *Planned return* and its attribute *Provisional*, set the browser to Home Assistant's time zone, or use `thriftherm.set_away`.

### From automations

`thriftherm.set_away` with `return_time`, or with `clear_return_time: true` for no end. There every time in the past is an error, including one of today. Every time counts as it comes, midnight too.

`datetime.set_value` on *Planned return* reads values the way the fields send them instead: midnight while nothing is planned becomes the 23:59 placeholder, on a later day too. And while *Planned return* is unavailable (Thriftherm not loaded), Home Assistant drops `datetime.set_value` without an error. `set_away` reports one. So automations should use `set_away`.

### Return by presence

With people chosen in the options, Thriftherm ends *Away* as soon as one of them comes home. It takes the same path as a planned return that is reached: back to Auto, and the return is cleared.

- **Only coming home counts:** a change of the person to *Home* (`home`) from a known place, that is *Away* (`not_home`) or a zone. Whoever is home when *Away* is switched on does not end it, since away is usually switched on when leaving. One person is enough.
- **Unknown is no news:** `unknown` and `unavailable` change nothing, the last known place counts. Someone who was out, then unavailable for a while and then home has come home.
- **After a restart** the place a person has then is taken as it is. A person who only shows up afterwards does not count as coming home: whether they just came or were there all along cannot be told.
- **Leaving** never switches to *Away*. The planned return still works next to it, and only the people's state in Home Assistant is read.

### Damp guard

If the air in a room gets closer to its dew point than 3 degrees while you are away (default, *Away: dew-point margin for humidity guard*), Thriftherm raises the target. It then stands 1 degree above the room temperature, at most at the comfort temperature. Reason: *Away, raised against damp*. The upper limit keeps a humidity sensor stuck near 100 % from pulling the target up degree by degree.

## Changes by hand

What a change by hand does and where you see it is in the [user guide](GUIDE.md#changes-by-hand). Here is how Thriftherm recognises one.

Thriftherm writes setpoints, so it has to know who changed one. Home Assistant says so itself: every change carries where it comes from.

| From | Example | A change by hand? |
|---|---|---|
| Thriftherm itself | its own command and the device's answer to it | never |
| Somebody in Home Assistant | dashboard, app, voice assistant | always, at once |
| An automation or a script | "23 °C before the shower", also one run by the clock | always, at once |
| At the device | the knob on a valve, the heat pump's remote, the maker's app; also what changed while the device could not be reached (a room thermostat only while Home Assistant runs: back after a restart with another value, the plan applies again) | yes, unless the device explains the change itself (a rule of Versatile Thermostat's own, a late radio echo with Better Thermostat). On the heat pump only once it has had two minutes to follow a command |

A setpoint somebody else sets on a thermostat or on the heat pump starts a cycle at once, without waiting for the next one. An automation of your own to speed the display up is therefore not needed.

### Echo filter

Better Thermostat rewrites the valve setpoint every few seconds. When a Zigbee reply arrives late, Better Thermostat takes the old value for a turn of the knob. The echo filter (Options → Control parameters, on by default) recognises this: when Better Thermostat jumps to a value the valve already showed within the last minute and left again (e.g. 16 → 16.5 → 16), the jump is ignored and the planned setpoint is sent again. A real turn of the knob brings a new value and is taken over. The room's *Thermostat plan* sensor shows when an echo was last ignored.

### Turning the knob of a valve behind a room thermostat

The room thermostat is the first to judge a turn of the knob. With Better Thermostat that depends on its *Child lock* switch for the room.

- **Child lock off:** Better Thermostat takes the number the valve shows after the turn as the target for the room. Thriftherm keeps that as a change at the device. Mind that this is the number on the valve, not the difference: with the valve showing 16 °C for a room at 18.5 °C because of Better Thermostat's correction, three clicks down make it 14.5 °C for the room.
- **Child lock on:** Better Thermostat sets the valve back and keeps its target. Thriftherm keeps to that too: the turn does not count.
- **The lock on the valve itself** is a separate thing. Lifting it at the valve does not switch off Better Thermostat's child lock.
- **Versatile Thermostat without *follow underlying temperature change*** does nothing at all about the turn. Then Thriftherm takes it over itself after five seconds, as a difference: three clicks down are 1.5 degrees less for the room.

### Valves driven directly

What a valve driven directly gets is in the [guide](GUIDE.md#valves-driven-directly-without-a-room-thermostat-preview). Here are the rules.

| What | Rule |
|---|---|
| Way | external temperature where the valve has an input (and its sensor selection is not disabled in HA); else a calibration offset; else a corrected setpoint; without a current temperature the setpoint only |
| Setpoint | while the room wants heat (it calls for the boiler or heats along): target + the largest of the valve's opening threshold (TRVZB/TRVZBT: *temperature accuracy*) and "tolerance above the target" + 0.2, rounded up to the valve's steps; else the target. So the valve is open while the boiler runs for the room and shuts at the target afterwards. Only with an own boiler Thriftherm runs actively; with district heating, without a boiler or in *Observe only* always the target: there the valve is the one thing that controls the room, and no call starts a burner. The lead applies only to thermostats with a control of their own. The valve's "idle" does not keep the room from calling |
| Corrected setpoint | target plus the valve's own reading less the room's, damped over 30 minutes, −2 to +3 degrees, in the valve's steps (rounded up below the target, down again only a step and a half lower), changed every 10 minutes at most; taken off upwards once the room reaches its target and given back only 0.2 degrees below it; a turn counts without it |
| External temperature | the room sensor to 0.1 degrees, on a change of 0.1 degrees or more (60 seconds apart at least), else anew every 25 minutes; at once when the valve shows 0 (after a restart) or went back to its own sensor by itself |
| Room sensor counts as fresh | 2 hours old at most (as long as a TRVZB/TRVZBT holds a value itself), or its device reports other values meanwhile or ZHA has seen it (Home Assistant does not write an unchanged value anew), then up to 24 hours; with *room sensors report only on a change* as for the call |
| Sensor selection | on the room while the room sensor is fresh, else on its own sensor; never against a choice by hand. "Remote source offline" (a TRVZB/TRVZBT 2 hours without a value) only gets the new value |
| Offset | room less the valve's own reading, damped over 30 minutes, in the valve's steps, changed every 10 minutes at most |
| Valve exercise | a valve that was not open for 7 days (TRVZB/TRVZBT 84 hours) gets the top and the bottom of its setpoint range twice, 90 seconds at least each (about two with cycles a minute apart); open means it reports "heating", for a TRVZB/TRVZBT also a setpoint 0.5 degrees above its reading, or an opening Thriftherm set (a TRVZB/TRVZBT's opening is otherwise its limit, 100 % from the factory). Begins 10 to 18 o'clock only, one valve a cycle, not while the boiler heats, the room calls or its window is open, nor for a valve switched off or out of reach |
| Window | after the window delay the valves off (default) or the frost limit as setpoint without a lead (option); once shut, on again and to the target. An off for the window is no change by hand; an off by a person stays |
| Further valves | the room's setpoint, a new one at once, the same one again every 5 minutes at most while one shows something else |
| Valve off | gets nothing, the mode is yours |
| A write fails | the rest of the cycle is dropped (no selection without a value), next try after 2, 4, 8 … minutes, hourly at most |
| Better Thermostat drives the valve again | the valve gets nothing more from Thriftherm |
| Never written | child lock, the valve's window detection, weekly schedule, mode |

### What is no change by hand

- **The command did not arrive.** If the heat pump shows something else after a command and nobody changed it, the command is sent again: after 2, 4, 8 … minutes, hourly at most, for as long as the unit does not carry it out. The command shows how many in a row (*Commands in a row the unit did not carry out*). Only when Home Assistant was restarted between the command and the difference can the two no longer be told apart. The difference then counts as a change at the unit.
- **The thermostat rounds.** A thermostat in whole degrees that answers 21.5 °C with 22 °C shows our setpoint as it can hold it. That is no override, and nothing is written against it. If it showed 22 °C already, so that no answer comes, 21.5 °C goes out once more and is then taken as its answer.
- **Switching a thermostat off** asks for no temperature. That makes no override.

This has one limit: when a device writes its state within a few seconds of a command, Home Assistant passes that change on as the command's, whatever changed. A press on the remote in exactly those seconds therefore counts as whoever commanded last.

## Pre-heating

Thriftherm starts early enough for the room to be warm when a comfort block begins:

start = block start − (target − current) / heat-up rate − margin

- The heat-up rate is learned per room, apart for boiler and heat pump ([What is learned](#what-is-learned)). The plan uses the source that will heat the room: in a room of the heat pump that is the heat pump if it may heat and was the cheaper one last, or in the mode *Heat pump only*. Otherwise it is the boiler.
- With the boiler a learned rate counts alone only from three heating periods on. Before, the default heat-up rate stands in for the periods missing and the median of them counts: a single period moves nothing, two that agree decide. One period at a cycling boiler measures its lockout rather than the room.
- A room at least 0.5 degrees below its target, its source on, is heating up even when it does not rise further for an hour: the time up to its last sample there counts. Over two hours or more a rise of 0.2 degrees is enough, and a pace slower than 0.1 degrees an hour is learned as 0.1. So a room at a cycling boiler learns its 0.1-0.3 degrees an hour, not only quick periods. Just below the target a period still ends at its highest point.
- A room rising half a degree within ten minutes gets the warmth from elsewhere (a shower, the sun, an appliance): the period so far does not count, a new one begins.
- Until something is learned, 0.8 degrees an hour is assumed for the boiler and 0.5 degrees an hour for the heat pump (default, *Default heat-up rate*): that is what the heat pump gives at its least power.
- Once the room's cool-down coefficient is known too, the rate holds for the weather of now: the heating power, less what the room loses at the present gap to outdoors, at least 0.1 degrees an hour.
- *Longest preheat* in the room settings limits the lead with either source (empty: at most 4 hours, 0: no pre-heating; with the boiler also longer than 4 hours, with the heat pump never), and the room then calls within its block; while it wants heat the heating curve learns nothing.
- With the boiler, pre-heating starts at most 4 hours ahead by default: with longer pre-heating a cycling boiler brings no more heat into the room, it only costs gas. Before the return from *Away* this limit does not apply: after days at the away temperature several degrees are often missing.
- With the heat pump, pre-heating starts at most 4 hours ahead, also where no boiler helps. If that is not in time, the boiler helps or the heat pump runs higher, depending on the option; with *Warm up slower* the boiler helps only once it is projected half a degree short, with *Air conditioner alone* not at all ([Held at its minimum](#held-at-its-minimum)). Starting earlier gains little: in the simulation, 12 hours ahead had it run at its minimum all night, the rooms still stayed below 21 °C, and the night setback was gone.
- The margin is 20 minutes (default).
- Rooms are pre-heated for blocks that begin within the next 12 hours.
- Before a return from *Away* the same sum applies. The aim is the temperature the schedule gives at the return: from the time ranges in the room options, or from the week of the schedule helper. If the return falls into the last half hour of a comfort time or onto its end (a room with a *Longest preheat*: only onto its end), the aim is what follows, mostly the setback: no pre-heating for those few minutes of comfort. If the pre-heating for the next comfort time after the return has to begin before the return, the room is pre-heated for it, as without *Away*. If the setback is below the away temperature, the room stays at the away temperature until the return. If a schedule helper does not tell its blocks, Thriftherm knows only its next change and assumes at most one before the return.

## Boiler control

How to use it is in the [user guide](GUIDE.md#boiler-control).

### Flow

- **Heating curve:** a straight line through two points, by default 55 °C at −10 °C and 30 °C at +15 °C. Without an outdoor temperature Thriftherm takes the middle of the two points.
- **On top comes what the room that needs the most asks for.** The other rooms' valves take less ([Load classes and values per room](#load-classes-and-values-per-room)). The room asks for:
  - its learned correction;
  - while it calls, a demand extra of 8 degrees times its heat demand. 100 % heat demand means: the room is 2 degrees below target (default, *Deviation for 100 % demand*), looked ahead by its trend for half an hour (default, *Trend look-ahead*);
  - while it heats up on an extra, its extra for the [heat-up speed](#heat-up-speed).
- **May heat up slowly** (room option): such a room gets neither the demand extra nor the heat-up extra. While another room calls, it asks for no more than that room and never sets the flow; calling alone, its correction applies. While held back and for half an hour after, its slow rise counts neither for learning the heating curve nor for the extra at the boiler's limit.
- **Limits:** only the sum is limited to the minimum and maximum.
- **Rises are limited:** at most 5 degrees per 10 minutes, counted from where the rise began, and never more than 5 degrees above the value last sent, also after a pause without a setpoint. So the boiler does not jump from 30 to 60 °C. Frost protection ignores the limit.
- **A rise waits in the lockout:** while the boiler reports its overrun or burner lockout after a heating run (S.5 to S.8), a higher setpoint goes out only once it may light again. A rise in that time made it light minutes early, one start more each time. Frost protection and *Quick heat-up* do not wait, and after 30 minutes at most the rise goes out anyway. While it waits, *Boiler command* shows *Boiler in its lockout: the rise waits* under *Waiting for*. Boilers without a status code are not affected.
- **Heating and blocking** change at most every 5 minutes. Frost protection is exempt.
- **Frost protection** heats until the room is 1 degree above the frost temperature. So a room right at the limit does not switch the boiler on and off every few minutes. A room with its window open counts as no frost room for the first 30 minutes (the cold at the sensor is the window's), after that it does again (a window forgotten); a valve driven directly then does not stay off but gets the frost target. A room nothing measures any more has no frost protection from Thriftherm: a repair notice says so after half an hour.

### The boiler's own limit

If the boiler's least power is far more than the radiators take, it reaches the flow it is sent within a minute or two, runs its pump on and waits out its lockout. On average far less arrives than was sent. Then the heating curve is not too low.

- **Recognised** after half an hour of heating: at least two short burns in the hour (5 minutes at most in the median), and the flow measured is on average, over half an hour, 8 degrees or more below the flow sent. The *Learning state* shows the mean in the attribute `flow_mean_c`.
- **The heating curve is not raised then** (learning state: reason `boiler_limit`). Trials upwards go back unjudged.
- **More is sent instead** (attribute `boiler_limit_k`) while a calling room rises slower than planned (at least 0.2 degrees an hour): 2 degrees once the last step has stood 45 minutes and been judged. Once all rooms rise with room to spare for half an hour, it goes back by 1 degree, but never below a value at which a room rose too slowly again after a step back.
- **Upper limit:** 55 °C for a *Condensing boiler* (option, on by default: its efficiency falls with a hot return), otherwise the maximum flow temperature. The limited rise and the wait in the lockout still apply.
- **Learned** per room that sets the flow, per load case and per outdoor range of 5 degrees (attribute `boiler_limit_learned_k`): what the rooms rose reliably with in a heating phase. A single phase moves nothing; two that differ by more than 1 degree in the same direction move it by 2 degrees at most. The next heating begins with what was learned, blended between two ranges (each range stands for its middle) so the start does not jump at a range border. If another room calls along, the extra stays; more only if that room's line learned more.
- **After a short pause:** if the boiler heats again within two hours in the same outdoor range, it begins a step below what the last heating ended with. So the extra does not have to be built up again from 0 after a lockout. Frost protection alone begins without the extra.

### When a room calls the boiler

- A room calls from 0.3 degrees below target and stops once it is less than 0.1 degrees below. Both are settings (control parameters → expert: *tolerance below the target* 0.2 to 0.5, *tolerance above the target* −0.1 to 0.5); a wider band has the boiler start less often, and the room swings more. The learning rules go by the band set: a call counts as holding when it starts at most 0.2 degrees lower than the start (down to 0.5 below target at least), and "the room does not get there" begins 0.1 degrees short of the start (0.2 at least). While the boiler helps the heat pump ([Held at its minimum](#held-at-its-minimum)), the heat pump's rooms call from 0.2 degrees below target until they are there.
- **The thermostat has a say:** if it reports that it does not heat (`hvac_action` *idle* or *off*, its valve shut), the room does not call the boiler, even where Thriftherm would (*The thermostat does not heat: no boiler call*). Heat for a shut valve helps no room. The hysteresis runs on meanwhile, a thermostat that heats never calls by itself, and one without this report changes nothing ([#3](https://github.com/alpha-uniform/thriftherm/issues/3)).
- **Stall:** if the call has run for an hour, the room is at most 0.3 degrees below target and rises more slowly than 0.15 degrees an hour, it counts as reached. It calls again only when it falls 0.5 degrees below target or its target changes. An unknown trend, say right after a restart, is no stall.
- **When the target goes down** (an override ends, say), a running call is judged again by the start threshold.
- **End of comfort:** no room calls in the last half hour of a comfort period, except one with a *Longest preheat*, where a new call begins up to 5 minutes before the end. The heat would arrive too late. This also holds just after the end while the schedule has not switched yet (up to 2 minutes).
- *Quick heat-up* and the rooms of a balancing run are exempt from the stall and end-of-comfort rules. A room the boiler helps for the heat pump calls in the last half hour too: the heat pump stays at its minimum for it, so nothing else would add the peak. For such a room a stall needs two hours at most 0.2 degrees below target, barely rising; it calls again once it falls 0.3 degrees below. Otherwise a room whose sensor never quite reaches the target would have the boiler cycle for one radiator all comfort long.

### Heating along

- While the boiler runs anyway, other rooms in their comfort period that are below target get 0.5 degrees more (reason *Heating along*).
- A room whose pre-heat would start within the hour starts now (reason *Pre-heating early*), unless it has a *Longest preheat*.
- Why: one radiator takes about 1 kW, while the boiler burns at 8 kW or more. More open radiators mean longer burner runs and fewer starts.
- In the setback a room below its setback target heats along up to that target, never past it (reason *Heating along up to its setback*). It lacks the heat anyway; heated along now, it needs no start of its own later. A thermostat with a control of its own (Better Thermostat) gets its target only and opens in part by itself.
- A valve driven directly that has an opening limit (Sonoff TRVZB/TRVZBT: *valve opening degree*) opens only in part while heating along, by how much the room lacks of its target, in steps of 10 % from 20 %: at 0.1 degrees 30 %, at 0.2 degrees 50 %, at 0.3 degrees 70 %, from 0.45 degrees as far as you set it. So the room takes the heat over the whole burner run instead of reaching its target quickly and shutting. It changes only once 10 percentage points more or less are asked for: a larger one then at once, a smaller one 10 minutes after the last change at the earliest. Your setting is the top; Thriftherm remembers it (through a restart as well) and sets it back as soon as the room calls itself, stops heating along, its window opens, the valve is exercised or Thriftherm goes. In *Observe only* Thriftherm writes nothing.
- A room that calls itself but does not set the flow opens in the same way. There is one flow for all radiators, and the room that needs the most sets it (often a small radiator in the bathroom). On that flow a large radiator gives off more heat than its room needs: fully open the room overshoots, the valve shuts, and the boiler, which cannot go below its least output, cycles. Thriftherm knows the flow each room would ask for itself (heating curve, its learned line, its demand) and works out the share of the radiator's output the room needs: ((own flow − room temperature) / (flow sent − room temperature)) to the power of 1.3. The valve opens to that share, in steps of 10 % and never below 20 %. Only a room needing 80 % or less is throttled; above that the valve stays as far open as you set it, because a valve passes hardly less at 90 % than fully open, and so little surplus brings no room past its target. A throttled valve opens fully again once the room needs 90 %. It changes only at 10 percentage points more or less, larger at once, smaller after 10 minutes at the earliest. Example: the bathroom sets 55 degrees, the living room would need 45 degrees at 21 degrees in the room; it needs 64 % of the output, its valve opens to 60 %.
- Fully open (as far as you set it) stays the valve of the room that sets the flow, and of every room that falls behind: 0.5 degrees or more below its target, calling for a quarter of an hour and rising more slowly than 0.2 degrees an hour, or slower than its heat-up is planned. The same at frost protection, a quick heat-up and bathroom drying, and while Thriftherm only observes the boiler. What the boiler is sent on top at its own limit does not count as flow here. A room whose valve was limited this way tells the heating curve and the boiler's limit something again only once its valve was fully open for half an hour: its slow rise was the valve's, not the flow's. That time is not booked to its own line either. A valve without an opening limit stays as it was. The sensor *Learning state* shows the flow per room, the valves limited this way and the learned correction as attributes.
- How far the valve opens is learned per room, one step of 10 percentage points a call at most: if the limited valve has to be opened fully again because the room falls behind (within half an hour of the limit, the target unchanged), it opens 10 points further the next time. If the call ends with the valve limited and the room rises 0.3 degrees above its target in the following 45 minutes, it opens 10 points less the next time; that does not count while the room heats along or its window is open. The correction stays between −30 and +50 points, outlasts a restart and goes with *Reset learning* (rooms). Why: the own flow of a room that hardly ever sets the flow is hardly learned, and a valve half open passes more than half the heat.
- Rooms that heat along never call by themselves and cannot keep the boiler running.
- A room whose thermostat does not want to heat does not heat along: 0.5 degrees more would open its valve, and next time the room would call the boiler itself.

### Outages and resending

- **Resend:** Thriftherm sends its command every 2 minutes. Without one the boiler returns to its knob after 9–16 minutes. A lost telegram is harmless that way, and a Home Assistant that stops hands the boiler back to its knob.
- **Short dropouts:** adapters lose the eBUS signal for a second now and then. Only a signal that stays gone for two minutes counts as a data outage.
- **After a restart** Thriftherm waits up to five minutes for the room sensors before it blocks heating. Until then it sends nothing, and the boiler keeps its last command.
- **A room sensor out for a moment** (Zigbee reports "unavailable" briefly) is replaced by the thermostat's reading without a message. Only after 10 minutes does "uses the thermostat's own temperature" show and safety count as degraded. The learning pauses from the first moment.
- **Silent radiator thermostat:** a thermostat counts as silent when it has not answered a setpoint for half an hour and nothing was heard from its valve since, when all its entities have been unavailable for half an hour, or after six hours without any report. Behind Better Thermostat (or Versatile Thermostat over a climate) a setpoint counts as answered only once a valve behind it has reported, because the wrapper confirms at once. A fixed limit of two and a half hours would raise false alarms: Zigbee valves that report the same value again leave no trace in Home Assistant. Any change of one of the thermostat's entities counts as a sign of life; a report with unchanged values leaves no trace in Home Assistant. With ZHA, ZHA's own *Last seen* counts as well, unless ZHA marks the device unavailable.

### Hot water detection

ebusd does not report hot water reliably on every boiler, so Thriftherm recognises it itself. Where the boiler reports a status code, that counts. Where a hot water sensor is set up (a boiler without ebusd), it counts: while it says *off*, Thriftherm does not guess from the temperatures, only gas burnt with the heating blocked still counts as hot water. Without either, or while the sensor is unavailable, it is hot water when:

- gas burns (above 1000 W on the gas meter) although heating has been blocked for at least two minutes;
- the flow is more than 15 degrees above the heating flow that was sent;
- the return is more than 1 degree above the flow (only without a status code);
- the flow is more than 2 degrees above the heating maximum, while that maximum is in force, i.e. while Thriftherm sends a flow or a block.

The first two react within a minute; the temperatures only arrive every few minutes. *Boiler hot water active* stays on for 10 minutes after the last sign, 2 minutes with a status code or a hot water sensor. Learning pauses for an hour so shower water does not teach the heating curve.

What the boiler is doing shows in *Boiler state* where its status code (ebusd *Statenumber*) is set up: the code of its display (S.xx) in words, that is standby, starting the burner, heating, overrun, burner lockout, hot water, heating blocked, frost protection, waiting for water or self-test. The code itself is in the attribute *code*.

**Warm start.** A combi boiler keeps its hot water exchanger warm and burns briefly about once an hour for it, also with heating blocked. It then reports the same status code as when heating (S.4). If heating has been blocked for at least two minutes, the boiler still reports heating and its heating pump stands, that is this warm start: it does not count as a burner start of the heating, and its gas counts as hot water, also what the gas meter reports shortly after. If the pump runs while it burns, the boiler really heats, for example because the block did not reach it; without a pump sign nothing counts as a warm start. Learning does not pause for a warm start, the heating circuit stayed cold, and the hot exchanger afterwards is no sign of hot water for 20 minutes.

### Fresh readings

ebusd reads the boiler's values one after another, so flow and return would otherwise be minutes old.

- Thriftherm raises the poll priority of flow, return, the boiler state, the heating pump and the status code in ebusd.
- This is renewed every 10 minutes, so an ebusd restart hardly shows.
- On top, Thriftherm requests them directly once a minute: with a gas meter while gas is burning, without one all the time.

These are read requests only; nothing is written to the boiler.

### ebusd: pump and status values

The last field of the ebusd message `Status01` is called the pump state, but it follows the heating demand: it can read "off" while the pump runs. So Thriftherm reads:

- the pump itself from **`WP`** (d.10);
- the display code from **`Statenumber`**: 8 = S.8 burner anti-cycling, 7 = S.7 pump overrun, 31 = S.31 no heat demand.

`Status01` still tells hot water apart and stays in use for that. Without `WP` and `Statenumber` Thriftherm falls back to `Status01`.

**Pump mode:** with the pump mode *post-run* a radiator far from the boiler can stay cold, because the water circles through the bypass. With pump mode *permanent* it warms.

## Heat-up speed

The setting is in the [user guide](GUIDE.md#heat-up-speed).

**Why:** after a raised target the flow can stay at a modest value for a long time while the boiler cycles, and the room arrives late.

**Start and end:** a heat-up starts when a room that calls is 1 degree or more below its target. It ends once the room is 0.2 degrees below, or no longer wants heat.

**Measuring:**

- The first verdict comes 20 minutes after the start. The flow rises by at most 5 degrees per 10 minutes, and the radiator has to warm through first.
- After that Thriftherm measures every 20 minutes how fast the room itself has risen since the last verdict.
- A stretch only counts if the boiler heated in it, Thriftherm controlled it actively all the time, and the room's valve was open all the time (the thermostat did not report "not heating").
- The room must still be at least 0.5 degrees below target. Closer, the valve throttles, and the rise says nothing any more.
- The measure is the rise in the room, not the spread: a small radiator and a room that loses much heat look alike at the boiler.

**Verdict** after each stretch that counts:

| Rise in the room | Extra |
|---|---|
| slower than half the speed | 4 degrees more |
| slower than four fifths of the speed | 2 degrees more |
| more than one and a half times the speed | 2 degrees less |
| in between | stays |

- The extra goes up to 16 degrees, and the flow never above its maximum.
- If the flow stood at its maximum in the stretch, was rising as fast as it may, or what the room asks for still lay below the flow minimum, the extra does not grow: more would not arrive. It may still go down. Otherwise it would grow without moving the flow.
- A heat-up that was done much faster than asked (on average since its start more than one and a half times the speed, after at least 10 minutes) takes 2 degrees off, but only if the room reached the target it headed for, the flow was Thriftherm's all the time and the boiler burnt.

**Effect:** the extra is multiplied by the room's heat demand (0 to 100 %). The closer the room gets to its target, the smaller it is.

**Remembering:** the extra at the end of a heat-up is where that room's next heat-up starts. It survives a restart. With the heat-up speed at 0 no heat-up runs; the remembered values are kept for later.

**Learning:** while a room heats up on an extra, the heating curve learning pauses (reason *a room heats up on an extra*). A boiler cycling on the higher flow would otherwise teach the curve to go down.

## Learning

What is learned and where you see it is in the [user guide](GUIDE.md#learning).

### What is learned

| Area | What is learned | From |
|---|---|---|
| Boiler | heating curve correction per load class and room, in two parts, ±10 degrees each: **level** (at every outdoor temperature) and **slope** (in full at −10 °C, not at all at +15 °C) | flow/return spread, how fast rooms warm up, and short cycling |
| Rooms | heat-up rate per room and heat source (degrees an hour) | heating periods with the window closed, in which exactly one heat source reaches the room, at least 30 minutes long and at least 0.5 degrees of rise, or at least 2 hours and 0.2 degrees (details under [pre-heating](#pre-heating)). With the boiler it counts on its own only from three periods, before that mixed with the starting value. The heat pump counts only at its least power: from 10 minutes after its compressor started, not while it rests, heats up quickly, dries or runs higher. When the source changes, the period up to then does not count. A period ends at its highest point: after an hour without a new high (not while the room is 0.5 degrees or more below its target), or once the room is 0.3 degrees below it. Heat from elsewhere ends it without a value. The median of the last 10 counts |
| Rooms | cool-down coefficient per room (1/h): drop per hour = coefficient × (inside − outside) | stretches without heating, window closed, at least 5 degrees warmer inside than out, at least an hour long and at least 0.3 degrees of drop. The median of the last 10 counts |
| Rooms | heating power per room and heat source (degrees an hour without losses) | heat-up rate plus the losses during that period. Unlike the raw rate it holds in winter too |
| Heat pump | COP map over outdoor temperature | heat and electricity of the heating time, see [Heat pump](#heat-pump) |
| Air conditioner | extra draw while resting and extra cost of a start, per outdoor unit | its power meter, only while the preview *switch off instead of resting* is on; *Reset learning* and another meter start anew |

**At the flow minimum the curve does not learn upwards.** On a mild day the curve lies below the minimum, and the minimum is sent. A room that does not get there then needs more than the minimum; that says nothing about the curve on a cold day. A step used to raise the value by the whole gap up to the minimum, and the value ran away within a few steps. Now the learning holds still there, and the learning state shows *A room does not get there, but the flow stands at its minimum*. If that lasts, the minimum is too low for this room, and you raise it in the boiler options.

**At the limit of the correction** (±10 degrees for level or slope) a step goes only up to the limit, or it is dropped. The learning state then shows *Heating curve correction at its limit (level or slope, ±10 degrees each)* until no step has met the limit for two hours and 10 minutes. Which line it is shows in the attribute `curve_by_load`. If a single room stays there, the cause is usually not the curve but that room's radiator or hydraulics.

### Level and slope

A learning step is shared between level and slope by where the outdoor temperature lies between the two points of the curve. The flow at the current outdoor temperature moves by the full step.

A step on a mild day thus mostly moves the level, one in the cold mostly the slope. That is how a heating curve is set by hand: too cold only in winter means steeper, too cold in between means higher. What is learned in autumn therefore hardly touches the winter.

### Telling the burner

Thriftherm tells the burner by the best sign the installation has:

1. a gas meter: above 1000 W counts as burning;
2. else the boiler's status code;
3. else a flame sign of the boiler's own, or its pump state.

A gas meter is not needed. Burner runs for hot water never count.

### Spread or the rooms' progress

While the boiler runs through, Thriftherm judges the curve after each review window of 20 minutes. The spread is smoothed for that.

**How many rooms call:** one open radiator returns the water almost as warm as it went out. The spread therefore judges the curve only while enough rooms call:

- Enough means: at least the *Share of rooms …* (boiler options, 0.5 by default) of the rooms that can take heat right now, rounded up and at least one.
- A room can take heat if its temperature is known and heating is allowed in it. An open window, or a thermostat switched off or silent, leaves it out.
- Rooms that merely heat along are not counted as calling.
- The spread must have been measured with enough rooms for a whole review window. What was collected with too few rooms is dropped.
- Below that, only the progress of the calling rooms counts.

**Rules:**

| Finding | Curve |
|---|---|
| spread below 5 degrees, and no room lags or makes slow progress | down |
| spread above 15 degrees, and a room has more than 30 % heat demand | up |
| a room with more than 30 % heat demand rises more slowly than 0.2 degrees an hour | up |
| every calling room has 10 % heat demand or less, and no room lags | down |

A room whose progress says nothing about the flow (see [Guards against learning nonsense](#guards-against-learning-nonsense)) never raises the curve.

### Cycling

A cycling boiler never gives a settled spread. Then the rooms decide.

- **Cycling** means: at least 3 burner starts in the last hour, and the finished burner runs last 5 minutes or less (median).
- **Up by one step** when a called room lags, its own call has run for at least 30 minutes and heating has been released for as long (reason *Boiler cycles and a room does not reach its target*). Lagging means: at least 0.2 degrees below target and rising more slowly than 0.2 degrees an hour. A room the stall rule has given up on counts too.
- **Heating up is no holding.** A room preheating, heating up quickly or heating up to a raised target counts as lagging only once it rises slower than its heat-up is planned. A step in that time never counts as having helped: after the heat-up, or after three hours, the line goes back to its start, without a hold.
- **Such a step is a trial.** Thriftherm notes how fast the room was rising at the step. If 90 minutes later the room still lags and does not rise at least 0.1 degrees an hour faster, what counts is whether the burner has run longer since than in the hour before. If other rooms began or stopped heating along since, or opened their valves otherwise, the burner ran for them too: then the trial says nothing either. If it has not, the trial says nothing: the step stays, the next one is no larger and carries the trial on, at most 2 degrees above its start. If it has, or the 2 degrees are reached, everything back to the start is taken back, and for a day there is no further one for this room in this load class (learning state: *More flow did not help this room*). Then the radiator, the valve or the short burner run holds it back, not the curve. If it rises faster or lags no more, the step stays. With several rooms lagging the next one has its turn.
- **If the step up did not help, less is tried.** Then the flow makes no difference to the room at this point of the curve. So Thriftherm takes a step down at once, on trial as well, though never below the common correction. If the room does not rise 0.1 degrees an hour slower afterwards, it stays; otherwise it is taken back (learning state: *Less flow left this room worse off*), and the value is not lowered again for a day. A value that is high only because more did not help comes down a step a day that way.
- **Down by the calls.** A room that holds its target swings by a tenth or two; its trend over 90 minutes shows nothing. What the flow does for it shows in how fast a **holding call** gets it from 0.3 degrees below its target to it. Three such calls in a row at 0.6 degrees an hour or more lower the room's value by a step (reason *Boiler cycles*). For that the boiler must have been released and cycling all through the call, and no other room may have set the flow, neither by its value nor by its demand boost. Any slower call and any lagging start the count over, and so does a day without a brisk call.
- **What is no holding call:** a call that began with a new target or more than 0.5 degrees below it (that is a heat-up), one with a quick heat-up, a valve shut or the heat pump helping, one that ended by a stall, a window or the end of comfort, the first after an airing, and one in which the sensor reported a single step only. It counts neither for nor against.
- **This step is a trial too.** If the room lags within three hours after it, it is taken back instead of being answered by a new step up, and the value is not lowered again for a day.
- **Call log:** each room's last ten calls are in the diagnostics (`boiler_memory.calls`: room, end, minutes, rise, pace, flow sent, burner starts of the last hour, verdict). They stay local.

A lower flow minimum means less heat in the room, not fewer burner starts.

### Load classes and values per room

The flow a flat needs depends on the outdoor temperature, on how many radiators take heat, and on each radiator: a small radiator in a cold room needs more than a large one.

Thriftherm therefore keeps three load classes: one room calls, a few, the majority. Within each class every room has a correction of its own, with level and slope. Six numbers per room say which flow suits which outdoor temperature and number of rooms.

**The majority** is more than the *Share of rooms …* of the rooms that can take heat right now (by default more than half). With four rooms, two are a few and three the majority; with three rooms, two are the majority already.

- **The room that needs the most sets the flow.** There is one flow for all radiators. Of the rooms that want heat, the one whose value and extras ask for the most sets it. The others' valves take less. Which room that is depends on the radiator, the walls and the windows, not on the room's size.
- **A room that does not get there raises only its own value.** It starts from the flow that was actually sent: a room that got more than its own value and still does not get there needs more than that. The kitchen not getting there says nothing about the living room.
- **Steps down and steps for the spread** move the value of the room that set the flow. After a step down no room that wants heat stays above the new value. Otherwise the next of them would set the flow at once, and it would never come down.
- **No room has to heat on its own for this.** Every time a room calls along with others, its own progress is judged, and it gathers its own hours of operation.
- **A learning step only moves the class it was taken in.** Otherwise one room alone would drive the common correction up, and several rooms together would start from there.
- **A new class only counts after ten minutes.** With a third room calling on and off, the flow would otherwise change by the minute. When the class changes, the flow moves by the difference between the two curves; the flow limits always hold. While no room calls, the class stays until Thriftherm blocks heating.

**Starting without a value of its own:**

- A room without a value of its own takes its own value from the nearest class with **more** rooms, for it is the same radiator. Not the other way round: with one room calling the boiler cycles, and its flow averages far below the setpoint. What the room learned then would be too much among several rooms.
- If there is none, the common correction applies. It also applies while no room has called since the release. Whoever had switched the values per room off before (the option is gone since 2026-11-13) has the correction learned there: every room starts from it and learns a value of its own from then on. Values per room from the time before are forgotten once at the first start, so the flow stays as it was.
- The value stays borrowed until the room takes its first step of its own: if its source changes or is reset, it follows. Each room gathers its own hours of operation.

### Guards against learning nonsense

**When the boiler learns:**

- only in *Active* mode;
- at the earliest 10 minutes after the burner starts, and from at least 10 samples;
- never while hot water is made, a setpoint changed in the last 20 minutes, a quick heat-up, a drying, a heat-up on an extra ([heat-up speed](#heat-up-speed)) or a pre-heating with *Longest preheat* runs, during a boiler fault, without an outdoor temperature, or while the safety state is not OK.

After each such pause the learning waits a full review window of 20 minutes and counts only the burner runs of that time. What came before belonged to another setpoint, a drying or the boiler's own knob.

**Waiting time and daily allowances** are shared by all classes and rooms:

- at least 90 minutes since the last step before a step up, an hour before a step down. That is how far back the rooms' trend looks: earlier it does not show yet what the last step did;
- per day at most 10 degrees up and 4 degrees down.

**Rooms whose progress says nothing about the flow**, neither for more nor for less (the rules on the spread hold regardless):

- **A room whose target changed within the last 90 minutes.** Its trend still holds the time before, and it is heating up, not holding. The heating curve is for holding; heating up is what the demand boost and the [heat-up speed](#heat-up-speed) are for. The time outlasts a restart and saving the options; after an open window it starts over. A comfort block shorter than 90 minutes with its preheat therefore never raises the curve; its holding calls can still lower it.
- **A room whose sensor has not reported for 90 minutes.** A sensor that reports only on a change of about a degree (a Shelly H&T, say) shows a flat line for hours and then jumps. The flat line is silence, not a room standing still ([#7](https://github.com/alpha-uniform/thriftherm/issues/7)). Anything else from the same device counts as a report too, the humidity say, and with ZHA its *Last seen*. Zigbee2MQTT does not write an unchanged value again: otherwise a room whose temperature stays the same for hours would count as silent.
- **A room in a quick heat-up:** a wish for a while says nothing about the heating curve, which is to hold the temperatures planned.
- **A room heating up to plan** (pre-heating, or a raised target it has not reached yet), as long as it rises at least as fast as planned. Behind the plan it counts.
- **A room with a change by hand while it is still heating up to it.** Once it is within 1 degree and holds there, it counts like any room; otherwise a household that heats by hand only would never teach anything.
- **A room whose thermostat says it is not heating right now** (Better Thermostat and Versatile Thermostat say so). Its valve is shut although the room is below target, and a hotter flow would only shut it sooner.
- **A valve driven directly that cannot be open right now:** during its exercise or at 10 % battery or less. A valve switched off or silent takes the room's heating away anyway.

### Step sizes

Steps grow with certainty: coarse first, then fine.

- **A step up after a step up** doubles: 1, 2 degrees, no more.
- **A step against the one before** halves, down to 0.5 degrees.
- **A step down after a step down** is the first step again. Steps down never grow: comfort comes before saving.
- Within a load class the last step of that class counts. A step the bathroom alone took says nothing about the next one for the whole flat.
- No step goes further than the flow can follow within its limits, nor further than the daily allowance still lets it. If less than 0.5 degrees is left, there is no step.
- After three hours without a step a run starts at the first step again: 1 degree while **Learning**, 0.5 degrees while **Refining**. *Refining* applies after six changes or after a day without a change.

### How long learning takes

The overview is in the [user guide](GUIDE.md#how-long-learning-takes). Here is the reckoning behind it. It follows from the rules above, not from a whole measured season.

**Heating curve, upwards.** A room that lags gets a step 30 minutes after its call began at the earliest, and its target must have stood for 90 minutes. The steps grow 1, 2, 2, 2 degrees, 90 minutes apart: a curve 7 degrees too low is caught up in about 6 hours this way; there are never more than 10 degrees a day.

**Heating curve, downwards.** At most 4 degrees a day, an hour apart. If the boiler runs through, the spread decides every 20 minutes. If it cycles, each step needs three brisk holding calls in a row; such calls are rare, typically one or two steps a day, so a curve 4 to 6 degrees too high needs 2 to 6 heating days. Whether holding calls reach the needed 0.6 degrees an hour at all is the biggest uncertainty. So there is also the **lowering probe**: once the line that sets the flow has held for a day and at least eight hours of heating, with no room lagging, heating up or with its window open, and no hot water within the last hour, its level comes down 1 degree on trial; if any room lags afterwards the step goes back, and in that outdoor range it goes on in half degrees (every two days, weekly after a second take-back). Brisk holding calls count with a boiler running through as well where the spread cannot judge (too few rooms, no return sensor).

**Rare load classes** gather their hours of operation slowly: a class such as "a few" or "the majority" can take months to get there.

**Slope.** On mild days a step goes almost entirely into the level ([level and slope](#level-and-slope)). The slope learns only on days well below 0 °C; in a mild winter only in the next season.

**Heat-up rate and cool-down coefficient.** The median of the last ten values counts. The cool-down coefficient applies from the first value; the heat-up rate with the boiler only from three periods, until then the default heat-up rate fills the missing places ([pre-heating](#pre-heating)). With a setback there are one or two heat-up periods and one cool-down period a day: a first cool-down value after a day, a heat-up rate of its own with three periods after two to four days, the full series after one to two weeks. A room with a fixed target swings by only 0.2 to 0.4 degrees just below its target; that is enough for no period, and it keeps the default heat-up rate. Cooling down is learned only when it is at least 5 degrees warmer inside than outside, so mostly not above about 16 °C outside.

**COP map.** A band of 2 degrees outdoor temperature is known after 3 hours of running at least power. If the weather stays in one band 4 to 8 hours a day and the heat pump runs for half of that, that is 1 to 3 days. A band in which the central heating is cheaper learns only through learning runs of one hour, at most one a day: at least 3 days with suitable weather, realistically 1 to 3 weeks. The frequent bands (about 0 to 12 °C) are thus known after 2 to 4 weeks, frost bands only in frost. Until then the neighbouring band or the adjusted starting curve applies; it is adjusted from the first known band on.

## Heat pump

How to use it is in the [user guide](GUIDE.md#heat-pump-optional).

### Measuring the COP

The COP is the heat the heat pump puts into the air, divided by the electricity it uses.

- **Heat:** from the airflow and the difference in heat content between intake and outlet air. Temperature and humidity of the intake air and the temperature of the outlet air count for that.
- **Airflow:** from the fan speed through the curve (speed → m³/h) from the setup, times the duct factor. Just outside the curve (up to 20 % above or below) Thriftherm goes on with the fan speed. With the compressor standing between two starts, further below too: otherwise the heat of the pause would be missing and the whole cycle would be dropped.
- **Duct factor:** it corrects the airflow, not the heat. Against the resistance of the ducts the fan moves less air at the same speed. Heat the ducts give off on the way stays in the home and is no loss.

A reading only counts once the unit has settled:

- the compressor has run for at least 10 minutes, also with a shorter warm-up time set: right after a start it speeds up for a while;
- no quick heat-up and no drying: the COP stands for the least power the heat pump runs at;
- the power is at least 150 W (default);
- the outlet air is at least 3 degrees warmer than the intake air (default) and changes by at most 0.5 degrees a minute (default);
- both temperature sensors are available, the last report at the outlet is at most 60 minutes old and at the intake at most 3 hours (default, *COP measurement* in the fine tuning). Such sensors report only when the value changes, so a quiet sensor is still right; the limit counts only once the other sensors of its device are silent too, at the outlet 6 hours at most, at the intake a day. An outlet value from before the compressor started does not count; Dips and defrosts fall out through the operating state and the limits of this list, not through age;
- the value is not above 60 % of what physics allows (Carnot, from the temperatures of the two coils).

The COP shown needs at least 12 valid readings (default), cleaned of outliers and smoothed. Otherwise it reads "unknown" instead of an invented number.

**COP over the cycle:** a heat pump that cycles because its setpoint is reached never gives a settled value. The whole cycle counts then: heat and electricity are added up from one compressor start to the next, the off time with its standby power included. This COP (attribute *COP over the last on/off cycle*) is lower than in a continuous run. The sensor shows it, but it decides nothing: a short run at 2.3 would choose the central heating, which stops the heat pump, which makes the next short run. What short runs truly cost is in the COP map. With the compressor standing, an outlet sensor past its limit that shows no heat counts as no heat: in a long pause it has nothing to report.

**COP map:** The choice between heat pump and central heating goes by the settled COP while there is one, otherwise by the map. In it Thriftherm adds up heat and electricity in steps of 2 degrees of outdoor temperature: over all of the heating time, with the start, defrosts and the fan run-on. Running above the least speed (quick heat-up, drying, lift) does not count, with its run-on, nor does a rest with the compressor standing and no heat. Nor does an outlet sensor that hangs: under a settled compressor with its fan turning it shows less than the *Minimum air temperature rise* or more heat than a COP of 7, or it has reported nothing since the compressor started. So a start counts only once the sensor has reacted, and then in full; if it stays silent for 10 minutes or up to the stop, the run drops out with its run-on. In a defrost this does not apply. The COP of a step is heat times the duct factor over electricity. A new duct factor so only rescales the map; another fan stage in normal operation or another airflow curve starts it anew, because the old heat cannot be recomputed for that. Old data fades with the run time in the step (half-life 100 hours), and a step that does not run for a summer keeps its values.

From 3 hours of run time a step counts as known. Until then what is known next to it applies, then the value from the table before this change (basis *Old table*: it could not be converted, its value counts as one hour of run time only and goes once the step is known). For the others Thriftherm uses a curve after typical data sheets and fits it with a factor from the known steps, weighted by run time; the factor starts at 80 %. With a model picked in the outdoor unit form under *COP values of this model*, steps without a measurement of their own take that model's shipped values, and outside them the curve fitted to those values (basis *Measured on the same model*). The *COP correction* (−40 to +40 %) shifts these estimates, the general curve without a model included. What your own unit measures always comes first and is never shifted. Shipped so far: the Midea PortaSplit, measured on one unit at −6 to 16 °C outside.

**Learning runs:** if an outdoor temperature step is not known yet, or is known but has not run for a week, and the estimated COP is at least 85 % of the break-even COP, the heat pump may run there for an hour to measure, even if the central heating would be cheaper right now. That happens only when a room needs heat or is being dried, and at most once a day per step. Switch it off with *Allow learning runs* under *Air conditioners: fine tuning → When it runs*.

### Lockouts

- **Too dear:** if the settled COP stays below the *Break-even COP* for 30 minutes, the heat pump heats dearer than the central heating and is locked out (parameter *Lockout after icing / inefficiency*, 120 minutes by default). The COP of a short run does not count for this. A rest of up to an hour in between does not interrupt the time as long as the next run gives such a value again; so a change between running and resting with the map standing high ends too. In the mode *Heat pump only* there is no such lockout, and one under way ends at once when you switch to *Heat pump only*.
- **Icing or frequent defrosts:** this lockout protects the unit and always runs to its end.

### Frost protection

Without central heating (set up with *None – air conditioner and room control only*) the heat pump is the only heat Thriftherm controls. It then holds the away temperature in away mode and the frost protection temperature in the mode *Off (frost protection only)*, and it heats a served room below the frost protection temperature in every mode, with the window open after 30 minutes, with the outdoor temperature unknown or below the minimum and with dear heat too, until the room is 1 degree above.

With a boiler or district heating it is the reserve: a served room that has been below the frost limit for 30 minutes without a break is heated by it the same way (*Frost protection: central heating not enough*). A central heating switched off for the summer, on its own knob or failed would otherwise let the room go on cooling. A restart does not start the 30 minutes anew. Icing, error codes and the safety fallback still stop it, and in *Observe only* nothing is sent.

### Efficiency by return temperature

A condensing boiler makes better use of its gas the cooler the water comes back. With *Efficiency follows the return temperature* (prices, off by default) Thriftherm takes that into the comparison with the heat pump. The typed efficiency then counts for a return of 45 °C:

| Return | 25 °C | 30 °C | 35 °C | 40 °C | 45 °C | 50 °C | 55 °C | 60 °C | 70 °C |
|---|---|---|---|---|---|---|---|---|---|
| Efficiency | +6.0 | +4.9 | +3.6 | +2.0 | 0 | −2.6 | −4.1 | −4.4 | −5.0 points |

- **Where the values come from:** a curve for natural gas from a paper on the British rating method for boilers in homes, read off the chart: [BRE 2016 (figure 2)](https://files.bregroup.com/bre-co-uk-file-library-copy/filelibrary/SAP/2016/CONSP-02---Seasonal-efficiency-of-condensing-boilers---V1.1.pdf). It is calculated and fitted to laboratory tests. [Bench tests of Brookhaven National Laboratory (slide 13)](https://www.energy.gov/sites/default/files/2013/12/f6/condensing_boilers.pdf) differ from it by about 2 points at most between 37 and 66 °C. It is an estimate; only a heat meter could measure the efficiency. Thriftherm never reckons with more than 98 %.
- **Which return counts:** the one the boiler would have at the planned flow. While the heat pump heats, the real return is cold and says nothing. So Thriftherm remembers from burner runs for the heating how far the return lies below the flow. Until an hour of burning has come together, the typed value holds, and so it does when Thriftherm plans no flow for more than two hours, for example with boiler control switched off.
- **Requirement:** the boiler follows Thriftherm's flow. With boiler control on *Observe only* and the boiler heating by its own curve, the estimate can be well off; leave the checkbox off then.
- **What to type:** the efficiency at a return of 45 °C. If you only know your boiler's annual figure, that one belongs to its usual return: subtract the table's value for that return, so 3.6 points at 35 °C.
- **What is not in it:** losses from cycling and standby. They weigh more on mild days, so the gain at a cool return may be smaller in reality.
- **If the heat source changes too often:** the efficiency moves the break-even COP. Then do not set both *Margin above break-even to prefer the heat pump* and *Margin below break-even to return to boiler* to 0 %.
- **Where you see it:** on the sensor *Break-even COP* as *Boiler efficiency used* and *Boiler return expected*.

With *Condensing boiler* switched off, the typed value always holds.

### Icing and defrosting

The Midea reports no defrost. Thriftherm infers it from patterns: in the temperatures at the indoor and outdoor coils, the air and the power.

| Sign | Meaning |
|---|---|
| outdoor coil rises by more than 5 degrees (default) within 2 minutes, the compressor runs, and the indoor coil falls by more than 1 degree | circuit reversed |
| indoor coil more than 5 degrees colder than the intake air twice in a row (without an intake reading: below 5 °C), compressor running | circuit runs backwards |
| outlet air less than 1 degree warmer than the intake air for 3 minutes, while heating has settled | cold outlet |
| power falls by more than 40 % within 2 minutes (from above 300 W), compressor running | power drop |
| outdoor coil more than 8 degrees (default) below the outdoor air for 10 minutes, compressor running | iced outdoor coil |
| below 5 °C outside and above 80 % humidity | icing weather, shown only |

- **A defrost cycle** is: circuit reversed, circuit runs backwards, or a cold outlet together with a power drop. It is counted once, however long it lasts. Its COP readings are dropped.
- **Locked out** after more than 3 defrost cycles in 90 minutes (default), or with an iced outdoor coil together with a cold outlet. An outdoor coil 8 to 12 degrees below the air alone is normal at full load in frost, and so is a power drop with it: that is the compressor slowing down.
- During a defrost and the short stop after it the run state shows *Defrosting*. The run goes on afterwards without a new warm-up, also after a restart of Home Assistant.
- Circuit and power are read while heating only. A compressor that starts to cool or to dry shows the same temperatures.

### Bathroom drying

- **Trigger:** the absolute humidity is more than 2.5 g/m³ above its baseline (default, *Trigger: rise in absolute humidity*). The baseline is the median of the last three hours without the last 20 minutes. With the relative humidity above 70 % already, 60 % of that rise is enough.
- **Start after the shower:** the rise only gives notice. The drying starts once the humidity has reached no new high (more than 0.2 g/m³ above) for three minutes, 20 minutes after the rise at the latest.
- **While drying** the heat pump blows with its strongest fan stage and the drying target temperature (22 °C by default), never above target plus 1.5 degrees. Its setpoint goes to 3 degrees above its own reading at once, also with the compressor standing; with it running 1.5 degrees are taken off first, because its reading then shows that much more. It stays there; it is set anew only if the unit stops itself. So it runs a little stronger than at its least power, and it does not rest. At the end of the drying, or at the limit of target plus 1.5 degrees, the setpoint goes straight back to a degree below its reading; it heats harder again only half a degree below that, out of a rest after the minimum pause. Without that the compressor can stand after *Dry now*. If it cannot heat right now, the drying waits with the time it has left.
- **End:** once the dew point is at least 4 degrees below the room temperature again and the absolute humidity at most 1 g/m³ above the baseline; at the latest after the longest duration (60 minutes by default). With a window contact the heat pump blows only while the window is open; with it shut the drying waits, and its time runs on. Without a window contact it blows with the window shut too.
- **Pause afterwards:** if a drying ended because of its longest duration, none starts by itself for three hours. The baseline still holds the air from before the shower in that time.
- **The button *Dry now*** starts at once and runs the full time, whatever the humidity and the window.

### Held at its minimum

The heat pump regulates on the air where it stands, not on the rooms it serves. Thriftherm therefore uses its setpoint for one thing only: it holds the compressor at its least power, where its COP is best. On a PortaSplit:

- A degree below its own reading it runs at 24 Hz and about 340 W, at a COP of 3.4 to 3.6.
- A degree above it, it drives itself up to 600 to 700 W, and the rooms rise by a degree an hour. That is how it ran up to 0.6.8, and the rooms got too warm.

How it runs:

- **Start:** when the coldest served room is at its target, the setpoint goes half a degree above the unit's own reading. That starts it gently; further above it, the PortaSplit starts at 60 to 79 Hz right away. After a long time off its own reading stands still, so the intake sensor counts then, as long as its last report is within its limit (default 3 hours).
- **Holding:** once the compressor runs, its own reading rises by about 1.5 degrees, and the setpoint then sits about a degree below it. There it stays: a new target of the rooms sends nothing, so the unit rarely beeps. It is set anew only when the unit stops by itself while a room is below its target, when its reading stays more than half a degree below the setpoint for 10 minutes, or once 15 minutes after a higher speed, then downwards only. With its reading 1.5 degrees above the setpoint for 5 minutes, a room short or not (at 2 degrees without the 5 minutes, at the earliest 10 minutes after the last setpoint), it goes to a degree below the reading, not while the heat pump runs higher: about 1.75 degrees above its setpoint the unit stops by itself otherwise. Never during a defrost and for 15 minutes after it.
- **If it stands on:** with a room 0.2 degrees below its target and its compressor still not running 5 minutes after the last setpoint, the setpoint goes to 1.5 degrees above its own reading, not before the minimum pause; with the heating helping already only after half an hour, with *Warm up slower* only 0.5 degrees below the target. 15 minutes after the start it is set a degree below its reading again. That can make its start harder for a minute to three (28 to 67 Hz). After a longer rest half a degree above often does not start it.
- **Resting:** with the coldest served room half a degree above its target, the setpoint goes to 17 °C (*Rooms warm: the compressor rests*), after the minimum run time at the earliest. The unit stays in heating and only its fan runs: out of heating it starts gently again, out of off or fan only it starts at 60 to 79 Hz. At the target it heats again, after the minimum pause at the earliest. Where the unit reads below 19 °C with its compressor running (1.5 degrees less standing), or when the compressor still runs 15 minutes after the resting setpoint, it is switched off.
- **Preview: switch off instead of resting** (fine tuning, off by default, active control only): every cycle Thriftherm estimates the pause of a resting unit. For each served room it is the shorter of two times: until it reaches its target at its learned cool-down, or until preheating for the next higher target has to begin. The first room counts. If a room has no learned cool-down or its window is open, there is no estimate and the unit rests. If resting through the pause costs more than 1.2 times a start, the unit is switched off (*Long pause: off instead of resting*). Not during a drying, a defrost or a quick heat-up. Once a room is too cool again it starts as ever, after the minimum pause at the earliest.
- **What it reckons with:** the extra draw while resting per unit: your value, else learned from the power meter, else 10 W. Learning happens only while the preview is on: 30 minute samples each while all units of an outdoor unit rest and while all are off. A rest counts only after the compressor has run since the unit was switched on (seen at the meter from 100 W, or by its frequency): before that a unit draws less than in the pauses after. A start costs 80 Wh more than a resume from rest. With a meter this is learned from the first 20 minutes of three starts and three resumes, at least 10 Wh.
- **If a room lags** (0.2 degrees below its target and rising more slowly than 0.3 degrees an hour for 10 minutes, or not making its preheat in time; a preheating room is judged only from half an hour after its preheat began, at its pace since), the option *When the air conditioner alone is not enough* decides. Only rooms whose radiator may heat count, so not one whose thermostat is switched off by hand; that one gets no help and reaches its target later. A room a little short that does not lag sets nothing off.
  - *Boiler or district heating helps* (default): the central heating helps until every room is at its target (attribute `boiler_helps`). The heat pump's rooms call it from 0.2 degrees below target. The heat pump stays at its minimum, as above it its heat costs more than the boiler's.
  - *Air conditioner pushes first, boiler helps later*: for units that stop themselves while the room is still cold, because they measure the warm air at their own coil or under the ceiling. One rule for every unit: the setpoint is the temperature the unit shows plus what the room lacks by its own sensor, plus a push of 0.3 of that and a slow sum of it. It is set anew every 10 minutes, and after 3 where the reading has come close to it. A change below 0.75 degrees is not sent, and in a run the setpoint is lowered only once it is more than 4 degrees above the reading. How hard it pushes is a choice per indoor unit, for the room it heats: soft keeps the setpoint 0.5 to 1 degree above the reading, normal 0.5 to 2, above normal 1 to 2.5, strong 1.5 to 3, very strong 3 to 3.5. Each time the unit stops itself in a run all the same, seen by the power meter of the outdoor unit, half a degree is added until the run ends, 4 degrees above at most. If it stops itself with the room no more than 0.3 degrees short, it rests instead, until the room is half a degree short. While another indoor unit keeps the same compressor running, a unit rests 0.2 degrees above the target already, after 5 minutes at the earliest. The central heating helps only a room that has lagged for half an hour, judged by its rise since the run began. Neither the COP nor the heat-up rates are learned from a run above the least speed. In the mode *Heat pump only* and without central heating it works the same without help.
  - *Air conditioner runs higher*, and likewise in the mode *Heat pump only* (except with *Warm up slower* or *Air conditioner alone*): its setpoint goes up half a degree every 10 minutes, 1.5 degrees above its own reading at most, and stays there until every room is at its target; its COP drops meanwhile. Then the setpoint goes straight back to a degree below its reading.
  - *Warm up slower*: it stays at its minimum, never runs higher, and the rooms take longer. The central heating helps only once a room is half a degree below its target (also in the setback), or a preheat is projected to be half a degree short of its comfort start, and then until every room is there. In a simulation with recorded days the rooms stayed closer to their targets that way than without that help, and the boiler ran in a few long runs instead of many short ones; what that costs or saves depends on prices and weather. In the mode *Heat pump only* nothing helps then.
  - *Air conditioner alone*: it stays at its minimum as well, and while it is the cheaper source its rooms do not call the boiler: they do not heat along, do not set the flow and teach the heating curve nothing. The boiler goes on heating the other rooms; while it runs for one of them, a room below its target takes some of that heat through its open valve. If the heat pump is dearer or blocked, the boiler heats all rooms. With district heating this means least power only, as there is nothing to block.
  - Without central heating (set up with *None – air conditioner and room control only*) it always runs higher, whatever is set.
- **Letting go:** when its control goes to *Observe only* or *Off*, or Thriftherm is disabled or deleted, a unit left at 30 °C, a drying's setpoint or pushed for its room is set to its lowest setpoint, where it rests; when Home Assistant stops, it gets the room's target instead, as it then goes on regulating alone; one at its least power or set by somebody meanwhile stays as it is. On a reload that goes on actively nothing changes.
- **More power** comes only from *Quick heat-up* (30 °C, fan high), a little more while drying (see above). Afterwards its reading falls with its power: 15 minutes later the setpoint is set once more from it, downwards only.
- **Fan:** otherwise it runs at the *Fan stage in normal operation* (default *Auto*; *Full* is the unit's strongest stage, a stage it does not have counts as *Auto*). *Full* gives about 7 % more heat than *Auto* at the same power, and *Auto* turns slower than *Silent* at low load; more air also carries more heat through the ducts into the rooms. It is louder for that. Drying and quick heat-up give the stage back afterwards. If the unit still has the stage it was given last, it gets a newly chosen one once; a stage chosen by hand stays.
- **Central heating cheaper:** while somebody still wants a served room warm, it rests as above at 17 °C in heating (*Central heating cheaper*): the room will be wanted again soon. Once the heat pump is cheaper again it restarts softly. If the central heating stays cheaper for an hour, it is switched off without a fan run-on. During a defrost and for 15 minutes after it, it keeps its setpoint, and whether it rests or goes off is decided afterwards; the same when the rooms are warm. Resting costs 9 W more than off, a hard start as much as 7 to 12 hours of rest.
- **It is switched off** when nobody wants a served room warm (away, mode off, frost protection); without central heating it holds the away and frost protection temperatures instead ([frost protection](#frost-protection)). After a long rest that happens without a fan run-on: the fan ran all along.
- It runs for at least 20 minutes and pauses for at least 10 minutes (default, *Minimum run time*, *Minimum pause*). A lockout ends a run at once.
- **Units that show no compressor frequency** (a climate entity without the attribute `compressor_frequency`) count as running while they heat. Thriftherm cannot tell then whether they stopped by themselves; their own thermostat starts them again.

The attributes `latched_setpoint_c` (the setpoint held) and `resting` (the compressor rests) show where the unit stands.

### Several air conditioners

The heat pump's state is split into **outdoor unit** (group) and **indoor unit**. An outdoor unit has a power meter, a COP curve, a COP correction, a least outdoor temperature and its COP map; an indoor unit has its climate entity, its sensors with the airflow curve and the rooms it heats. All of them are equal entries under *Configure → Air conditioners*. With one indoor unit alone everything is calculated as before.

- **Decision per outdoor unit:** Thriftherm compares the COP of the outdoor unit with the *break-even COP* and decides, for all rooms of its indoor units together, whether the boiler or the air conditioner heats. The margins for switching over and back are one setting for all outdoor units (*Air conditioners: fine tuning*); each outdoor unit keeps track of which source it chose.
- **COP:** It is measured on every outdoor unit with exactly one indoor unit once intake temperature and humidity, outlet temperature and airflow curve are entered (the power comes from the power meter, without a usable meter value from the unit itself), under the same conditions as [above](#measuring-the-cop). Each outdoor unit has a map of its own. It is forgotten when the sensors, the curve, the room the unit stands in, the rooms served or the climate entity of its indoor unit change; *Reset learning* clears the maps of all outdoor units. On a multi-split and without sensors the chosen curve plus the *COP correction* apply. A map from the time with a single indoor unit stays stored on a multi-split, but does not decide and is not learned further. For the first indoor unit, value and origin are on the sensor *Heat pump command* (attributes *COP used* and *COP basis*); each further one has a sensor *COP for the decision* (attribute *Basis*).
- **Per indoor unit** the control works as above: setpoint at the minimum, resting, minimum run time and pause, icing, error codes. The air conditioner's sensor *command* shows the command, the reason, the rooms and `resting`; *Blocked for heating* shows the lockout with its reason.
- **Cannot heat:** an indoor unit whose modes (`hvac_modes`, while it is unavailable the ones shown last) lack `heat` is not planned for heating: no comparison, no command, no drying, no COP learning, no repair notice; *Dry now* and, in rooms without a thermostat or valves, *Quick heat-up* are unavailable. `auto` or `heat_cool` alone do not count; a unit whose modes were never known counts as able to heat.
- **Faults** apply per unit: If an air conditioner is not reachable or reports an error code, the message names it and the others keep running. A lockout for icing or economics applies to all indoor units on the same outdoor unit.
- **Power meter:** A meter can be entered per outdoor unit. It serves the COP measurement and the rest draw. If it is invalid or does not report a power in W or kW, the message names the indoor unit.
- **Limits:** A multi-split is only estimated, not measured. An indoor unit without compressor frequency counts as running while it is in heat mode. On a multi-split the compressor frequency is not used, even where a unit reports it (it belongs to the outdoor unit): every indoor unit counts as running while it heats, and what depends on it is missing, such as noticing a compressor that stopped by itself, and detecting defrost and icing from coil and power readings.
