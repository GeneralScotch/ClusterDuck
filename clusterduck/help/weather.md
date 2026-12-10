# Weather

The weather decides how far the rocket drifts and how its flight bends in the wind. Choose a model with *Weather model* in Set up's settings, then press **Set up…** for the Weather window. It shows only the settings the chosen model uses, checks what you type, and says at the bottom what the next run will fly.

## The models

- **Auto** (the default) flies *Multilayer* if the design's saved simulation uses wind at several heights, and *Basic* otherwise.
- **Basic:** one wind speed and direction at every height, in the standard atmosphere. Set the speed, direction, scatter and gusts in Set up's settings.
- **Multilayer:** wind at several heights, as OpenRocket's multi-level wind. Each row is an altitude, a speed, the direction the wind blows *from*, and optional turbulence. Use *Copy from design* to start from the design's levels, or *Load CSV…*. Say whether altitudes are above sea level or above the launch site, and optionally set the temperature and pressure at the site.
- **Advanced:** wind and air over height from a forecast, a balloon sounding or your own file.

## Advanced sources

- **Live forecast:** from Open-Meteo. The Met Office UKV 2 km model is used up to about 2 days ahead, the Met Office global model up to about 7 days, then NOAA GFS.
- **Forecast ensemble:** many forecasts at once (51 from ECMWF, or 31 from NOAA). Each run flies a different one, so the spread of the weather shows in the results.
- **Past forecast:** what was forecast for a time in the past, back to 23 March 2021. *Automatic* uses the Met Office global model from 12 August 2024, 06:00 UTC, and NOAA GFS before that: the Met Office archive holds only ground values for older dates. GFS is also used if the Met Office forecast is missing for the hour.
- **Balloon sounding:** a University of Wyoming balloon ascent at 00 or 12 UTC from the nearest of Lerwick, Albemarle, Watnall, Camborne, Herstmonceux or Castor Bay (or pick one).
- **My CSV file:** columns `altitude_m` (above sea level) and any of `temperature_c`, `pressure_hpa`, and `wind_speed_ms` with `wind_from_deg`.
- **Weather from an earlier run:** the `weather.json` a previous run left in its results folder.
- **Standard atmosphere:** no wind at all.

## The site and time

The site is not set here: pick it with *Launch site* under Essentials in Set up's [settings](help:simulate), where it applies to every weather model. This window shows it, and forecasts and the nearest balloon station are found for it. The date and time are in **UTC**. Click the date to pick a day from the calendar: ‹ and › change the month, « and » the year, and the keys work too (arrows, Page Up and Page Down, Shift for a year, Home for today, Enter to pick). Days the chosen source has no weather for are struck through, and the foot of the calendar warns when you go too far back or ahead. *Now* empties the date, so the run uses the time it starts. A design still at OpenRocket's default site in Florida is refused until you give a real site.

## What is sent over the internet

Forecasts and soundings are downloaded when the run starts. The site and time (or the station) are sent to the weather service; **nothing about the rocket is**. What arrives is saved as `weather.json` in the results folder, and also kept in ClusterDuck's settings folder (`weather` inside `%APPDATA%\ClusterDuck`), so changing the design or its settings and running again does not download the same weather twice. A kept download is used again for the same source, model, date and hour, and site (to about 10 m).

- **Past forecasts and balloon soundings** never change, so a kept one is used without asking.
- **Live forecasts and ensembles** do change. When one is already kept for the run, a window says how old it is and asks whether to download a fresh one: *Yes* downloads, *No* flies the kept one, *Cancel* does not run. With *Download again* ticked the window is not shown and a fresh forecast is always downloaded. A live forecast is deleted from the settings folder a week after its launch time.

A launch time left blank means the hour the run starts, so a kept forecast is only found again within the same hour. Type a launch time to keep using one forecast for several runs.

## Reading the result

Reports of Multilayer and Advanced runs have a **Weather** chart: wind speed, direction and temperature against height, with the nominal run, the median and the 5th to 95th percentile. Without wind scatter or an ensemble every run flies the same weather, so there is no spread to draw.

Forecasts are model values, not measurements at your field. The weather is one column over the launch site and does not change downrange.
