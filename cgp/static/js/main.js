// Collectd Graph Panel: interactive charts, live refresh, theme and filters.
// A module, so it runs once the page is parsed, after uPlot's deferred script.

import { setupCharts } from "./chart.js";
import { setupEmpty } from "./empty.js";
import { setupFilter } from "./filter.js";
import { setupLive } from "./live.js";
import { setupTheme } from "./theme-toggle.js";
import { setupTimes } from "./times.js";

setupTheme();
setupCharts();
setupEmpty();
setupLive();
setupFilter();
setupTimes();
