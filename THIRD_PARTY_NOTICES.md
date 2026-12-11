# Third-party notices

Thriftherm is MIT licensed (see LICENSE). It contains ideas and values from the projects below, written anew for
Thriftherm.

## Versatile Thermostat

Thriftherm's own controller for the opening of a radiator valve (`custom_components/thriftherm/engines/valve_tpi.py`)
follows the TPI formula of Versatile Thermostat and takes its starting coefficients (0.6 for the room, 0.01 for
outside), its cycle of five minutes, its minimum change of ten points and its note on the least opening of the Sonoff
TRVZB (3 %).

Source: https://github.com/jmcollin78/versatile_thermostat

```
MIT License

Copyright (c) 2022 Jean-Marc Collin

Permission is hereby granted, free of charge, to any person obtaining a copy
of this software and associated documentation files (the "Software"), to deal
in the Software without restriction, including without limitation the rights
to use, copy, modify, merge, publish, distribute, sublicense, and/or sell
copies of the Software, and to permit persons to whom the Software is
furnished to do so, subject to the following conditions:

The above copyright notice and this permission notice shall be included in all
copies or substantial portions of the Software.

THE SOFTWARE IS PROVIDED "AS IS", WITHOUT WARRANTY OF ANY KIND, EXPRESS OR
IMPLIED, INCLUDING BUT NOT LIMITED TO THE WARRANTIES OF MERCHANTABILITY,
FITNESS FOR A PARTICULAR PURPOSE AND NONINFRINGEMENT. IN NO EVENT SHALL THE
AUTHORS OR COPYRIGHT HOLDERS BE LIABLE FOR ANY CLAIM, DAMAGES OR OTHER
LIABILITY, WHETHER IN AN ACTION OF CONTRACT, TORT OR OTHERWISE, ARISING FROM,
OUT OF OR IN CONNECTION WITH THE SOFTWARE OR THE USE OR OTHER DEALINGS IN THE
SOFTWARE.
```

## Device facts

Names of device entities and model quirks come from zigbee-herdsman-converters (MIT, © 2018 Koen Kanters), ZHA and
zha-device-handlers and Home Assistant Core (Apache-2.0). Facts on valve behaviour from Better Thermostat (AGPL-3.0) are
facts only; no code of it is in Thriftherm.
