# Changelog

## 0.2.0

- Recording view: read the scope's full memory, zoom, move, save as a table or file, and open again without a scope.
- 35 measurements with statistics and a trend, on the whole screen or between the cursors.
- Spectrum, four maths channels, four references, and decoders for UART, I²C and SPI.
- All 15 trigger types can be set completely.
- The raw signal of a test can be opened in the recording view.
- The simulated scope has example signals: mains, PWM, UART, I²C and SPI.
- Security: a sequence made by someone else could put HTML in a saved report. That text is now escaped, and reports
  cannot run scripts.
- Fixed: a slow click on a button could be lost while the live screen was running.

## 0.1.1

- Licence: GNU General Public License, version 3 or later.
- Credits and licence texts are included in every package.
- The packages no longer contain a helper library of the build machine.
- First use on a real DS1054Z: connecting, live view and settings.

## 0.1.0

First version: scope view, probe profiles, test sequences with six examples, reports, command line, and packages.
