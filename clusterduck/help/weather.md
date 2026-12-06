# Weather

The weather decides how far the rocket drifts and how its flight bends in the wind. Choose a model with *Weather model* on the Simulate tab, then press **Set up…** for the Weather window. It shows only the settings the chosen model uses, checks what you type, and says at the bottom what the next run will fly.

## The models

- **Auto** (the default) flies *Multilayer* if the design's saved simulation uses wind at several heights, and *Basic* otherwise.
- **Basic:** one wind speed and direction at every height, in the standard atmosphere. Set the speed, direction, scatter and gusts on the Simulate tab.
- **Multilayer:** wind at several heights, as OpenRocket's multi-level wind. Each row is an altitude, a speed, the direction the wind blows *from*, and optional turbulence. Use *Copy from design* to start from the design's levels, or *Load CSV…*. Say whether altitudes are above sea level or above the launch site, and optionally set the temperature and pressure at the site.
- **Advanced:** wind and air over height from a forecast, a balloon sounding or your own file.

## Advanced sources

- **Live forecast:** from Open-Meteo. The Met Office UKV 2 km model is used up to about 2 days ahead, the Met Office global model up to about 7 days, then NOAA GFS.
- **Forecast ensemble:** many forecasts at once (51 from ECMWF, or 31 from NOAA). Each run flies a different one, so the spread of the weather shows in the results.
- **Past forecast:** what was forecast for a time in the past, from March 2022.
- **Balloon sounding:** a University of Wyoming balloon ascent at 00 or 12 UTC from the nearest of Lerwick, Albemarle, Watnall, Camborne, Herstmonceux or Castor Bay (or pick one).
- **My CSV file:** columns `altitude_m` (above sea level) and any of `temperature_c`, `pressure_hpa`, and `wind_speed_ms` with `wind_from_deg`.
- **Weather from an earlier run:** the `weather.json` a previous run left in its results folder.
- **Standard atmosphere:** no wind at all.

## Choosing the site and time

Pick a UK club field from the list, or type a latitude and longitude. Some of the listed points are a postcode or village near the field rather than on it. The date and time are in **UTC**; *Now* fills in the present. A design still at OpenRocket's default site in Florida is refused until you give a real site.

## What is sent over the internet

Forecasts and soundings are downloaded when the run starts. The site and time (or the station) are sent to the weather service; **nothing about the rocket is**. What arrives is saved as `weather.json` in the results folder and reused for the same request, unless you tick *Download again*.

## Reading the result

Reports of Multilayer and Advanced runs have a **Weather** chart: wind speed, direction and temperature against height, with the nominal run, the median and the 5th to 95th percentile. Without wind scatter or an ensemble every run flies the same weather, so there is no spread to draw.

Forecasts are model values, not measurements at your field. The weather is one column over the launch site and does not change downrange.
