---
name: beach-report
description: Grades days for going to the beach from the saved weather forecast (temperature, rain chance, UV). Use when the user asks if it's a good day for the beach, which day is best for the beach, or similar, e.g. "is tomorrow a beach day?", "should we go to the beach this weekend?".
---

# Beach report

Uses the `weather-tracker` MCP server's `get_forecast` and `refresh_forecast` tools.

City: the one the user names, otherwise Tel Aviv. Days: the ones the user asks about, otherwise today and the next 6 days. Run `date` and `date -u` to get today's date and the current UTC time; don't guess them.

## 1. Make sure the forecast is fresh

Call `get_forecast` for the city and days. If the returned days don't have a `precipitation_probability_max` field at all (absent, not null), the connected MCP server is running old code: don't refresh, because it would update temperatures but leave old rain and UV values. Ask the user to reconnect `weather-tracker` with `/mcp`, and stop.

Otherwise compare each day's `fetched_at` (UTC) with the current UTC time. Call `refresh_forecast` once if any of these is true:

- a requested day was fetched more than 8 hours ago
- a requested day within the next 7 days (today included) is missing
- a requested day has no `max_temp` or no `precipitation_probability_max`

If the refresh fails, continue with the saved data and tell the user how old it is.

## 2. Get the forecast

If you refreshed, call `get_forecast` again, using the city name that `refresh_forecast` returned. Otherwise use the result you already have.

The forecast covers only 7 days starting today. If a requested day is outside it, say there is no forecast for that day; don't estimate one.

## 3. Grade each day

Use `max_temp` and `precipitation_probability_max` exactly as returned, without rounding. Take the first row that matches:

| Grade | Max temperature | Rain chance |
|---|---|---|
| Not recommended | under 22°C | any |
| Not recommended | any | 30% or more |
| Excellent | 26°C or more | under 10% |
| Good | 26°C or more | 10% to under 30% |
| OK | 22°C to under 26°C | under 30% |

If a value needed for the grade is still null, say the day can't be graded and which value is missing. Never treat null as 0.

## 4. UV advice

Use `uv_index_max`, whatever the day's grade:

- 6 or more: warn that sun protection is important (sunscreen, hat, shade around midday)
- 3 to under 6: remind the user to use sunscreen
- under 3: no advice needed
- null: say the UV index isn't available

## Answer

Start with a direct answer to the question. Then give a table with one row per day: date and weekday, grade, max temperature, rain chance, max UV. For "Not recommended", say whether temperature, rain or both are the reason. Put the UV advice after the table, once, naming the days it applies to. End with when the forecast was fetched, in local time.
