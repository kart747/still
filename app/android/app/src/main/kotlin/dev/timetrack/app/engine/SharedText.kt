package dev.timetrack.app.engine

import android.content.Intent

/** Text or a link shared to timetrack from another app (Share → timetrack), held until the UI takes it. */
object SharedText {
    @Volatile private var pending: String? = null

    fun offer(intent: Intent?) {
        if (intent?.action != Intent.ACTION_SEND || intent.type?.startsWith("text/") != true) return
        if (intent.hasExtra(Intent.EXTRA_STREAM)) return // a text file: Boxes sends it
        val text = intent.getStringExtra(Intent.EXTRA_TEXT)?.take(10_000)
        if (!text.isNullOrBlank()) pending = text
    }

    /** Files were just shared: the UI shows the LAPTOP tab, where they are listed. */
    @Volatile var filesShared = false

    fun takeFilesShared(): Boolean = filesShared.also { filesShared = false }

    fun take(): String? = pending.also { pending = null }
}
