package io.dilfi5h.agentping.util

import android.util.Log
import java.time.Instant
import java.time.ZoneId
import java.time.format.DateTimeFormatter
import java.util.Locale

/**
 * In-process ring buffer log (in memory, capped at 600 entries), exported via the settings
 * page's "copy logs" button for troubleshooting.
 * Note: no call site may write sensitive values such as tokens.
 *
 * Timestamps use [DateTimeFormatter]: unlike a shared SimpleDateFormat it is immutable and
 * thread-safe, and log() is called from the service loop, OkHttp background threads and the
 * connectivity callback alike.
 */
object AppLog {
    private const val CAP = 600
    private val lines = ArrayDeque<String>(CAP)
    private val timeFmt = DateTimeFormatter.ofPattern("MM-dd HH:mm:ss.SSS", Locale.ROOT)
    private val zone = ZoneId.systemDefault()

    fun log(tag: String, msg: String) {
        val line = "${timeFmt.format(Instant.now().atZone(zone))} [$tag] $msg"
        Log.i("AgentPing", line)
        synchronized(lines) {
            if (lines.size >= CAP) lines.removeFirst()
            lines.addLast(line)
        }
    }

    fun dump(): String = synchronized(lines) { lines.joinToString("\n") }

    fun size(): Int = synchronized(lines) { lines.size }
}
