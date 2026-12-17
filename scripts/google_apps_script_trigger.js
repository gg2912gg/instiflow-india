/**
 * Optional 24/7 Cloud Keep-Alive for InstiFlow India (script.google.com)
 * Guarantees reliable 10-minute scans Mon-Fri during Indian Market Hours
 * even if GitHub Actions built-in cron queue throttles daytime schedules.
 *
 * Setup (60 seconds):
 * 1. Go to https://script.google.com -> New Project -> paste this code.
 * 2. Project Settings -> Script Properties -> add:
 *      GITHUB_PAT = <fine-grained PAT with Actions: Read & Write on gg2912gg/instiflow-india>
 * 3. Triggers (clock icon) -> Add Trigger -> triggerInstiFlowLive -> Time-driven -> Minutes timer -> Every 10 minutes.
 */
function triggerInstiFlowLive() {
  const now = new Date();
  const istStr = Utilities.formatDate(now, "Asia/Kolkata", "u,HH,mm"); // u: 1=Mon..7=Sun
  const [dayStr, hourStr, minStr] = istStr.split(",");
  const day = Number(dayStr);
  const mins = Number(hourStr) * 60 + Number(minStr);

  if (day > 5) return; // Weekend: markets closed
  const inMarket = mins >= 8 * 60 + 45 && mins <= 15 * 60 + 45;
  const inEodWindow = mins >= 18 * 60 + 15 && mins <= 20 * 60 + 45;
  if (!inMarket && !inEodWindow) return;

  const pat = PropertiesService.getScriptProperties().getProperty("GITHUB_PAT");
  if (!pat) throw new Error("Set GITHUB_PAT in Script Properties");

  UrlFetchApp.fetch(
    "https://api.github.com/repos/gg2912gg/instiflow-india/actions/workflows/instiflow-watcher.yml/dispatches",
    {
      method: "post",
      contentType: "application/json",
      headers: {
        Authorization: "Bearer " + pat,
        Accept: "application/vnd.github+json",
      },
      payload: JSON.stringify({ ref: "main" }),
    }
  );
}
