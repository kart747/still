package dev.timetrack.app.engine

import android.Manifest
import android.app.Activity
import android.app.Notification
import android.app.NotificationChannel
import android.app.NotificationManager
import android.app.PendingIntent
import android.content.BroadcastReceiver
import android.content.ClipData
import android.content.ClipboardManager
import android.content.ContentResolver
import android.content.ContentValues
import android.content.Context
import android.content.Intent
import android.content.pm.PackageManager
import android.net.Uri
import android.os.Build
import android.os.Environment
import android.os.Handler
import android.os.Looper
import android.provider.MediaStore
import android.provider.OpenableColumns
import android.util.Log
import android.webkit.MimeTypeMap
import android.widget.Toast
import androidx.work.BackoffPolicy
import androidx.work.Constraints
import androidx.work.CoroutineWorker
import androidx.work.ExistingWorkPolicy
import androidx.work.NetworkType
import androidx.work.OneTimeWorkRequestBuilder
import androidx.work.WorkManager
import androidx.work.WorkerParameters
import dev.timetrack.app.R
import java.io.File
import java.io.IOException
import java.util.concurrent.Executors
import java.util.concurrent.ScheduledExecutorService
import java.util.concurrent.TimeUnit
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.withContext

/** The Android side of [Box]: shared files in, received files into Downloads/still. */
object Boxes {
    private const val TAG = "Boxes"
    private const val WORK = "timetrack-outbox"
    @Volatile private var outbox: Outbox? = null
    @Volatile private var inbox: Inbox? = null
    @Volatile private var chat: ChatLog? = null
    private val copier = Executors.newSingleThreadExecutor()

    fun outbox(ctx: Context): Outbox = outbox ?: synchronized(this) {
        outbox ?: Outbox(File(ctx.applicationContext.filesDir, "outbox")).also { outbox = it }
    }

    fun chat(ctx: Context): ChatLog = chat ?: synchronized(this) {
        chat ?: ChatLog(File(ctx.applicationContext.filesDir, "chat.json")).also { chat = it }
    }

    private fun inbox(ctx: Context): Inbox = inbox ?: synchronized(this) {
        inbox ?: Inbox(File(ctx.applicationContext.filesDir, "inbox")).also { inbox = it }
    }

    /** Files shared from another app (Share → Send to laptop); returns how many there are. */
    fun offer(ctx: Context, intent: Intent?): Int = send(ctx, streams(intent))

    /** Files picked with the chat's + button. */
    fun picked(ctx: Context, data: Intent?): Int {
        val clip = data?.clipData
        val uris = if (clip != null) (0 until clip.itemCount).mapNotNull { clip.getItemAt(it).uri } else listOfNotNull(data?.data)
        return send(ctx, uris.filter(::foreign))
    }

    /** Opens a received file, or a link, from the chat. */
    fun open(activity: Activity, id: String): Boolean {
        val item = chat(activity).all().firstOrNull { it.id == id } ?: return false
        val view = when {
            item.uri != null -> Intent(Intent.ACTION_VIEW).setDataAndType(Uri.parse(item.uri), item.mime)
                .addFlags(Intent.FLAG_GRANT_READ_URI_PERMISSION)
            BoxNotices.isLink(item.body) -> Intent(Intent.ACTION_VIEW, Uri.parse(item.body.trim()))
            else -> return false
        }
        return try {
            activity.startActivity(view)
            true
        } catch (e: RuntimeException) { // no app for it, or the file was deleted
            false
        }
    }

    private fun send(ctx: Context, uris: List<Uri>): Int {
        if (uris.isEmpty()) return 0
        val app = ctx.applicationContext
        if (KeystorePairingStore(app).load() == null) {
            toast(app, "Pair with the laptop first")
            return 0
        }
        toast(app, if (uris.size == 1) "Sending to laptop" else "Sending ${uris.size} files to laptop")
        copier.execute {
            for (uri in uris) {
                try {
                    val name = nameOf(app.contentResolver, uri)
                    val input = app.contentResolver.openInputStream(uri) ?: throw IOException("nothing to read")
                    input.use { outbox(app).add(name, it) }
                } catch (e: BoxException) {
                    BoxNotices.failed(app, e.message ?: "")
                } catch (e: Exception) { // the other app's provider can throw anything
                    Log.w(TAG, "could not read a shared file: ${e.javaClass.simpleName}")
                    BoxNotices.failed(app, "A shared file could not be read.")
                }
            }
            kick(app)
        }
        return uris.size
    }

    /** Only content:// links from other apps: a file:// one could name this app's own private files. */
    private fun streams(intent: Intent?): List<Uri> {
        val uris: List<Uri?> = when (intent?.action) {
            Intent.ACTION_SEND -> listOf(
                if (Build.VERSION.SDK_INT >= 33) intent.getParcelableExtra(Intent.EXTRA_STREAM, Uri::class.java)
                else @Suppress("DEPRECATION") intent.getParcelableExtra(Intent.EXTRA_STREAM))
            Intent.ACTION_SEND_MULTIPLE ->
                (if (Build.VERSION.SDK_INT >= 33) intent.getParcelableArrayListExtra(Intent.EXTRA_STREAM, Uri::class.java)
                else @Suppress("DEPRECATION") intent.getParcelableArrayListExtra(Intent.EXTRA_STREAM)) ?: emptyList<Uri>()
            else -> emptyList()
        }
        return uris.filterNotNull().filter(::foreign)
    }

    private fun foreign(uri: Uri) =
        uri.scheme == ContentResolver.SCHEME_CONTENT && uri.authority?.startsWith("dev.timetrack.app") != true

    private fun nameOf(resolver: ContentResolver, uri: Uri): String {
        val name = resolver.query(uri, arrayOf(OpenableColumns.DISPLAY_NAME), null, null, null)?.use {
            if (it.moveToFirst()) it.getString(0) else null
        } ?: uri.lastPathSegment ?: "file"
        if ('.' in name) return name
        val ext = MimeTypeMap.getSingleton().getExtensionFromMimeType(resolver.getType(uri)) ?: return name
        return "$name.$ext"
    }

    /** Starts (or restarts, from the last stored part) the upload of everything queued. */
    fun kick(ctx: Context) {
        if (outbox(ctx).list().none { it.error == null }) return
        val req = OneTimeWorkRequestBuilder<SendWorker>()
            .setConstraints(Constraints.Builder().setRequiredNetworkType(NetworkType.CONNECTED).build())
            .setBackoffCriteria(BackoffPolicy.LINEAR, 30, TimeUnit.SECONDS)
            .build()
        WorkManager.getInstance(ctx).enqueueUniqueWork(WORK, ExistingWorkPolicy.REPLACE, req)
    }

    /** One look for things from the laptop. Never throws: the next look tries again. */
    fun receive(ctx: Context) {
        val app = ctx.applicationContext
        try {
            val info = KeystorePairingStore(app).load() ?: return
            val relay = RelayApi(info)
            inbox(app).receive(relay, info, AndroidSink(app))
            val waiting = chat(app).waiting()
            if (waiting.isNotEmpty()) chat(app).markReceived(waiting, relay.listBox("laptop"))
        } catch (e: IOException) {
            Log.i(TAG, "receiving stopped: ${e.message}")
        } catch (e: RuntimeException) {
            Log.w(TAG, "receiving failed: ${e.javaClass.simpleName}")
        }
    }

    private fun toast(ctx: Context, text: String) =
        Handler(Looper.getMainLooper()).post { Toast.makeText(ctx, text, Toast.LENGTH_SHORT).show() }.let { }
}

/** Uploads the outbox; survives the app being closed, and is retried when the network drops. */
class SendWorker(ctx: Context, params: WorkerParameters) : CoroutineWorker(ctx, params) {
    override suspend fun doWork(): Result = withContext(Dispatchers.IO) {
        val ctx = applicationContext
        val info = KeystorePairingStore(ctx).load() ?: return@withContext Result.success()
        try {
            val sent = Boxes.outbox(ctx).sendAll(RelayApi(info), info, { isStopped },
                progress = { BoxNotices.sending(ctx, it) },
                failed = { BoxNotices.failed(ctx, "${it.name}: ${it.error}") },
                delivered = {
                    Boxes.chat(ctx).add(ChatItem(it.id, mine = true, file = true, body = it.name,
                        atMs = System.currentTimeMillis(), size = it.size))
                })
            BoxNotices.sent(ctx, sent)
            Result.success()
        } catch (e: RelayAuthException) {
            BoxNotices.sent(ctx, emptyList())
            BoxNotices.failed(ctx, "The relay refused this pairing. Pair again.")
            Result.success()
        } catch (e: IOException) {
            Result.retry()
        }
    }
}

/** While the app is on screen, looks for things from the laptop every few seconds. */
class BoxPoll(private val ctx: Context) {
    private var timer: ScheduledExecutorService? = null

    fun start() {
        if (timer != null) return
        timer = Executors.newSingleThreadScheduledExecutor().also {
            it.scheduleWithFixedDelay({ Boxes.receive(ctx) }, 0, 5, TimeUnit.SECONDS)
        }
    }

    fun stop() {
        timer?.shutdown() // a download that is running finishes
        timer = null
    }
}

private class AndroidSink(private val ctx: Context) : BoxSink {
    override fun file(data: File, name: String, size: Long) {
        val mime = MimeTypeMap.getSingleton().getMimeTypeFromExtension(name.substringAfterLast('.', "").lowercase())
            ?: "application/octet-stream"
        val resolver = ctx.contentResolver
        val values = ContentValues().apply {
            put(MediaStore.Downloads.DISPLAY_NAME, name) // Android adds " (1)" when the name is taken
            put(MediaStore.Downloads.MIME_TYPE, mime)
            put(MediaStore.Downloads.RELATIVE_PATH, Environment.DIRECTORY_DOWNLOADS + "/still")
            put(MediaStore.Downloads.IS_PENDING, 1)
        }
        val uri = try {
            resolver.insert(MediaStore.Downloads.EXTERNAL_CONTENT_URI, values)
        } catch (e: RuntimeException) {
            throw IOException("could not create the file", e)
        } ?: throw IOException("could not create the file")
        try {
            (resolver.openOutputStream(uri) ?: throw IOException("could not write the file")).use { out ->
                data.inputStream().use { it.copyTo(out) }
            }
            resolver.update(uri, ContentValues().apply { put(MediaStore.Downloads.IS_PENDING, 0) }, null, null)
        } catch (e: Exception) {
            resolver.delete(uri, null, null)
            throw if (e is IOException) e else IOException("could not write the file", e)
        }
        Boxes.chat(ctx).add(ChatItem(Box.newId(), mine = false, file = true, body = name, atMs = System.currentTimeMillis(),
            size = size, uri = uri.toString(), mime = mime))
        BoxNotices.receivedFile(ctx, name, uri, mime)
    }

    override fun text(text: String) {
        Boxes.chat(ctx).add(ChatItem(Box.newId(), mine = false, file = false, body = text, atMs = System.currentTimeMillis()))
        BoxNotices.receivedText(ctx, text)
    }

    override fun damaged() = BoxNotices.failed(ctx, "Something from the laptop arrived damaged. Send it again.")
}

/** The Copy button on a received text. Not exported: only our own PendingIntents reach it. */
class CopyReceiver : BroadcastReceiver() {
    override fun onReceive(context: Context, intent: Intent) {
        val text = intent.getStringExtra(EXTRA_TEXT) ?: return
        context.getSystemService(ClipboardManager::class.java)?.setPrimaryClip(ClipData.newPlainText("From laptop", text))
        context.getSystemService(NotificationManager::class.java)?.cancel(BoxNotices.TAG, intent.getIntExtra(EXTRA_ID, 0))
        if (Build.VERSION.SDK_INT < 33) Toast.makeText(context, "Copied", Toast.LENGTH_SHORT).show() // 13+ shows its own
    }

    companion object {
        const val EXTRA_TEXT = "text"
        const val EXTRA_ID = "id"
    }
}

object BoxNotices {
    const val TAG = "box"
    private const val RECEIVED = "received"
    private const val SENDING = "sending"
    private const val SENDING_ID = 1
    private val LINK = Regex("https?://\\S+", RegexOption.IGNORE_CASE)

    fun isLink(text: String) = LINK.matches(text.trim())

    fun allowed(ctx: Context): Boolean =
        ctx.getSystemService(NotificationManager::class.java)?.areNotificationsEnabled() == true &&
            (Build.VERSION.SDK_INT < 33 ||
                ctx.checkSelfPermission(Manifest.permission.POST_NOTIFICATIONS) == PackageManager.PERMISSION_GRANTED)

    /** Each received item gets its own notification; the tag keeps these ids apart from the app's others. */
    private fun newId() = (System.nanoTime() / 1000 and 0x3fffffff).toInt() + 10

    fun receivedFile(ctx: Context, name: String, uri: Uri, mime: String) {
        val id = newId()
        val view = Intent(Intent.ACTION_VIEW).setDataAndType(uri, mime)
            .addFlags(Intent.FLAG_GRANT_READ_URI_PERMISSION or Intent.FLAG_ACTIVITY_NEW_TASK)
        post(ctx, id, builder(ctx, RECEIVED).setContentTitle("From laptop").setContentText("$name is in Downloads/still")
            .setContentIntent(PendingIntent.getActivity(ctx, id, view, PendingIntent.FLAG_IMMUTABLE)).setAutoCancel(true))
    }

    fun receivedText(ctx: Context, text: String) {
        val id = newId()
        val copy = Intent(ctx, CopyReceiver::class.java).putExtra(CopyReceiver.EXTRA_TEXT, text).putExtra(CopyReceiver.EXTRA_ID, id)
        val copyIt = PendingIntent.getBroadcast(ctx, id, copy, PendingIntent.FLAG_IMMUTABLE)
        val b = builder(ctx, RECEIVED).setContentTitle("From laptop").setContentText(text)
            .setStyle(Notification.BigTextStyle().bigText(text)).setAutoCancel(true)
            .addAction(Notification.Action.Builder(null, "Copy", copyIt).build())
        if (isLink(text)) {
            val open = Intent(Intent.ACTION_VIEW, Uri.parse(text.trim())).addFlags(Intent.FLAG_ACTIVITY_NEW_TASK)
            b.setContentIntent(PendingIntent.getActivity(ctx, id, open, PendingIntent.FLAG_IMMUTABLE))
        } else {
            b.setContentIntent(copyIt)
        }
        post(ctx, id, b)
    }

    fun sending(ctx: Context, o: Outgoing) = post(ctx, SENDING_ID, builder(ctx, SENDING)
        .setContentTitle("Sending to laptop").setContentText(o.name).setProgress(100, o.percent, false).setOnlyAlertOnce(true))

    fun sent(ctx: Context, sent: List<Outgoing>) {
        if (sent.isEmpty()) {
            ctx.getSystemService(NotificationManager::class.java)?.cancel(TAG, SENDING_ID)
            return
        }
        val what = if (sent.size == 1) sent[0].name else "${sent.size} files"
        post(ctx, SENDING_ID, builder(ctx, SENDING).setContentTitle("Sent to laptop").setContentText(what)
            .setAutoCancel(true).setTimeoutAfter(60_000))
    }

    fun failed(ctx: Context, why: String) = post(ctx, newId(), builder(ctx, RECEIVED)
        .setContentTitle("Not sent or received").setContentText(why).setStyle(Notification.BigTextStyle().bigText(why)).setAutoCancel(true))

    private fun builder(ctx: Context, channel: String): Notification.Builder {
        val quiet = channel == SENDING
        ctx.getSystemService(NotificationManager::class.java)?.createNotificationChannel(NotificationChannel(channel,
            if (quiet) "Sending to laptop" else "From laptop",
            if (quiet) NotificationManager.IMPORTANCE_LOW else NotificationManager.IMPORTANCE_DEFAULT))
        return Notification.Builder(ctx, channel).setSmallIcon(R.drawable.ic_stat_still)
    }

    private fun post(ctx: Context, id: Int, b: Notification.Builder) {
        if (allowed(ctx)) ctx.getSystemService(NotificationManager::class.java)?.notify(TAG, id, b.build())
    }
}
