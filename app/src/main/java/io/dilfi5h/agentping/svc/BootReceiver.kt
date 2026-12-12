package io.dilfi5h.agentping.svc

import android.content.BroadcastReceiver
import android.content.Context
import android.content.Intent
import android.os.Build
import io.dilfi5h.agentping.data.SettingsStore
import io.dilfi5h.agentping.util.AppLog

/** Start on boot: launch the foreground service only if a read token is configured (DESIGN.md §4). */
class BootReceiver : BroadcastReceiver() {
    override fun onReceive(context: Context, intent: Intent) {
        if (intent.action != Intent.ACTION_BOOT_COMPLETED) return
        if (!SettingsStore.get(context).flow.value.configured) return
        // Android 15 (API 35) refuses to launch a dataSync foreground service from
        // BOOT_COMPLETED: attempting it throws and, even when caught, the service would never
        // hold its notification. Skip the attempt and let the next app open start it from the
        // foreground instead of logging a failure on every boot.
        if (Build.VERSION.SDK_INT >= 35) {
            AppLog.log("BOOT", "skip service start: dataSync FGS cannot start from BOOT_COMPLETED on API 35+")
            return
        }
        PingService.start(context)
    }
}
