package dev.timetrack.app

import android.content.Intent
import android.os.Bundle
import dev.timetrack.app.engine.BoxPoll
import dev.timetrack.app.engine.Boxes
import dev.timetrack.app.engine.EngineChannel
import dev.timetrack.app.engine.Schedule
import dev.timetrack.app.engine.SharedText
import dev.timetrack.app.focus.GreyHours
import dev.timetrack.app.focus.Sessions
import dev.timetrack.app.focus.WatchService
import io.flutter.embedding.android.FlutterActivity
import io.flutter.embedding.engine.FlutterEngine

class MainActivity : FlutterActivity() {
    private var channel: EngineChannel? = null
    private val boxPoll by lazy { BoxPoll(applicationContext) }

    override fun onCreate(savedInstanceState: Bundle?) {
        super.onCreate(savedInstanceState)
        Schedule.ensure(this)
        GreyHours.reconcile(this)
        Sessions.reconcile(this)
        SharedText.offer(intent)
        // a restored or reopened activity still carries its old share: don't send the files again
        val again = savedInstanceState != null || intent.flags and Intent.FLAG_ACTIVITY_LAUNCHED_FROM_HISTORY != 0
        if (!again) offerFiles(intent)
    }

    override fun onResume() {
        super.onResume()
        // Not in onCreate: coming back to an app still in memory skips it, and Android may have
        // stopped the pause watcher in the meantime.
        WatchService.sync(this)
        boxPoll.start()
    }

    override fun onPause() {
        boxPoll.stop()
        super.onPause()
    }

    @Deprecated("FlutterActivity still reports results this way")
    override fun onActivityResult(requestCode: Int, resultCode: Int, data: Intent?) {
        if (requestCode == EngineChannel.PICK_REQUEST) {
            if (resultCode == RESULT_OK) Boxes.picked(this, data)
            return
        }
        @Suppress("DEPRECATION")
        super.onActivityResult(requestCode, resultCode, data)
    }

    private fun offerFiles(intent: Intent?) {
        if (Boxes.offer(this, intent) > 0) SharedText.filesShared = true
    }

    override fun onNewIntent(intent: Intent) {
        super.onNewIntent(intent)
        SharedText.offer(intent)
        offerFiles(intent)
    }

    override fun configureFlutterEngine(flutterEngine: FlutterEngine) {
        super.configureFlutterEngine(flutterEngine)
        channel = EngineChannel(this, flutterEngine.dartExecutor.binaryMessenger)
    }

    override fun cleanUpFlutterEngine(flutterEngine: FlutterEngine) {
        channel?.dispose()
        channel = null
        super.cleanUpFlutterEngine(flutterEngine)
    }
}
