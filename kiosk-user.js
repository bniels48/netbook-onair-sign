// Firefox kiosk profile for the door sign (old single-core Atom, ~1 GB RAM)

// --- fewer processes (biggest RAM saver) ---
user_pref("fission.autostart", false);
user_pref("dom.ipc.processCount", 1);
user_pref("dom.ipc.processCount.webIsolated", 1);
user_pref("dom.ipc.processPrelaunch.enabled", false);

// --- fewer disk writes ---
user_pref("browser.cache.disk.enable", false);
user_pref("browser.cache.offline.enable", false);
user_pref("browser.sessionstore.interval", 1800000);
user_pref("browser.sessionstore.max_tabs_undo", 0);
user_pref("browser.sessionstore.max_windows_undo", 0);
user_pref("browser.sessionstore.resume_from_crash", false);
user_pref("browser.sessionhistory.max_entries", 2);
user_pref("places.history.enabled", false);
user_pref("browser.formfill.enable", false);

// --- no GPU probing, plain software rendering (GMA 945 has no usable GL) ---
user_pref("layers.acceleration.disabled", true);
user_pref("gfx.webrender.software", true);
user_pref("webgl.disabled", true);
user_pref("media.hardware-video-decoding.enabled", false);

// --- let the muted Twitch player autoplay with nobody clicking ---
user_pref("media.autoplay.default", 0);
user_pref("media.autoplay.blocking_policy", 0);

// --- background chatter off ---
user_pref("browser.safebrowsing.malware.enabled", false);
user_pref("browser.safebrowsing.phishing.enabled", false);
user_pref("browser.safebrowsing.downloads.enabled", false);
user_pref("network.prefetch-next", false);
user_pref("network.dns.disablePrefetch", true);
user_pref("datareporting.healthreport.uploadEnabled", false);
user_pref("toolkit.telemetry.enabled", false);
user_pref("browser.shell.checkDefaultBrowser", false);
user_pref("browser.tabs.warnOnClose", false);
user_pref("browser.startup.page", 0);
user_pref("browser.newtabpage.enabled", false);
user_pref("browser.aboutwelcome.enabled", false);

// --- never show restore/crash/safe-mode prompts, even after power cuts ---
user_pref("browser.startup.couldRestoreSession.count", -1);
user_pref("toolkit.startup.max_resumed_crashes", -1);
user_pref("browser.sessionstore.resume_session_once", false);
user_pref("browser.crashReports.unsubmittedCheck.enabled", false);
user_pref("browser.crashReports.unsubmittedCheck.autoSubmit2", false);
user_pref("browser.tabs.crashReporting.sendReport", false);
user_pref("browser.disableResetPrompt", true);
user_pref("browser.warnOnQuit", false);
user_pref("browser.messaging-system.whatsNewPanel.enabled", false);
user_pref("app.normandy.enabled", false);

// --- trim memory further (this machine has ~1 GB and has hung with Firefox running) ---
user_pref("browser.sessionhistory.max_total_viewers", 0);
user_pref("browser.cache.memory.enable", false);
user_pref("image.mem.max_decoded_image_kb", 20480);
user_pref("javascript.options.mem.high_water_mark", 64);
user_pref("javascript.options.mem.gc_incremental_slice_ms", 20);
user_pref("media.memory_cache_max_size", 8192);
user_pref("extensions.update.enabled", false);
user_pref("browser.search.update", false);
user_pref("browser.urlbar.update2.engineAliasRefresh", false);
