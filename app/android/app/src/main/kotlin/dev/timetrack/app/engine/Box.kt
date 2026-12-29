package dev.timetrack.app.engine

import java.io.File
import java.io.IOException
import java.io.InputStream
import java.io.RandomAccessFile
import java.nio.file.Files
import java.nio.file.StandardCopyOption
import java.security.MessageDigest
import java.security.SecureRandom
import org.json.JSONException
import org.json.JSONObject

/** Sending again will not fix this; the message is for the user. */
open class BoxException(message: String) : Exception(message)

/** The relay was deployed before it could hold transfers. */
class RelayOutdatedException : BoxException("the relay needs updating (see relay/README.md)")

/**
 * Files and text sent between the phone and the laptop (protocol/README.md, "box"); mirrors
 * timetrack.relay.box. A transfer is parts 1..n and part 0, the sealed manifest, written last.
 */
object Box {
    const val PIECE = 1_000_000
    const val MAX_FILE = 100L * 1024 * 1024
    const val TEXT_MAX = 10_000
    private const val NAME_MAX = 200
    private val RESERVED = Regex("(con|prn|aux|nul|com\\d|lpt\\d)(\\..*)?", RegexOption.IGNORE_CASE)
    private val random = SecureRandom()

    fun aad(info: PairingInfo, to: String, id: String, part: Int): ByteArray = Crypto.aad(info.mailboxId, "box", "$to/$id/$part")

    fun newId(): String = ByteArray(16).also { random.nextBytes(it) }.joinToString("") { "%02x".format(it) }

    fun parts(size: Long): Int = ((size + PIECE - 1) / PIECE).toInt()

    fun sha256(f: File): String {
        val d = MessageDigest.getInstance("SHA-256")
        f.inputStream().use { s ->
            val buf = ByteArray(1 shl 16)
            while (true) {
                val n = s.read(buf)
                if (n < 0) break
                d.update(buf, 0, n)
            }
        }
        return d.digest().joinToString("") { "%02x".format(it) }
    }

    /** One part to the relay, with the refusals that waiting cannot fix told apart. */
    fun put(relay: Relay, id: String, part: Int, blob: ByteArray): Int = try {
        relay.putBox("laptop", id, part, blob)
    } catch (e: RelayStatusException) {
        throw when (e.code) {
            404 -> RelayOutdatedException()
            413 -> BoxException("too large for the relay")
            507 -> BoxException("too much is already waiting for the laptop")
            else -> e
        }
    }

    fun putManifest(relay: Relay, info: PairingInfo, id: String, m: JSONObject, nowMs: Long): Int {
        val body = m.put("v", 1).put("sent_ms", nowMs).toString().toByteArray(Charsets.UTF_8)
        return put(relay, id, 0, Crypto.sealGz(info.key, aad(info, "laptop", id, 0), body))
    }

    /** Sends text; returns how many laptops were listening (0 = it waits there). */
    fun sendText(relay: Relay, info: PairingInfo, text: String, nowMs: Long, id: String = newId()): Int {
        if (text.isBlank() || text.length > TEXT_MAX) throw BoxException("text must be 1 to 10,000 characters")
        return putManifest(relay, info, id, JSONObject().put("kind", "text").put("text", text), nowMs)
    }

    /** A plain file name: no folders, control or Windows-forbidden characters, never hidden. */
    fun safeName(name: String?): String {
        var t = (name ?: "").split('/', '\\').last()
            .filter { Character.getType(it).toByte() !in UNPRINTABLE }
            .map { if (it in "<>:\"|?*") '_' else it }.joinToString("").trim(' ', '.')
        if (RESERVED.matches(t)) t = "_$t"
        val dot = t.lastIndexOf('.')
        val hasExt = dot > 0 && t.length - dot <= 20
        val ext = if (hasExt) t.substring(dot) else ""
        var stem = if (hasExt) t.substring(0, dot) else t
        while ((stem + ext).toByteArray(Charsets.UTF_8).size > NAME_MAX) {
            stem = stem.dropLast(if (stem.length > 1 && stem.last().isLowSurrogate()) 2 else 1)
        }
        return (stem.trimEnd(' ', '.') + ext).ifEmpty { "file" }
    }

    private val UNPRINTABLE = setOf(Character.CONTROL, Character.FORMAT, Character.LINE_SEPARATOR, Character.PARAGRAPH_SEPARATOR)
}

/** A file on its way to the laptop. `error` is set once it can no longer be sent. */
data class Outgoing(val id: String, val name: String, val size: Long, val sentParts: Int, val error: String?) {
    val percent: Int get() = if (size == 0L) 0 else (sentParts * 100L / Box.parts(size)).toInt()
    fun toMap(): Map<String, Any?> = mapOf("id" to id, "name" to name, "size" to size, "percent" to percent, "error" to error)
}

/**
 * Shared files are copied here first, so they survive the app that shared them, a lost network
 * and a restart; an interrupted upload goes on from its last stored part.
 */
class Outbox(private val dir: File, private val clock: () -> Long = System::currentTimeMillis) {
    private val sending = Any()

    fun add(name: String?, input: InputStream): Outgoing {
        val id = Box.newId()
        val tmp = File(dir, "$id.tmp").apply { mkdirs() }
        try {
            var size = 0L
            File(tmp, "data").outputStream().use { out ->
                val buf = ByteArray(1 shl 16)
                while (true) {
                    val n = input.read(buf)
                    if (n < 0) break
                    size += n
                    if (size > Box.MAX_FILE) throw BoxException("${Box.safeName(name)} is over the 100 MB limit")
                    out.write(buf, 0, n)
                }
            }
            val m = JSONObject().put("name", Box.safeName(name)).put("size", size).put("added", clock())
            writeMeta(tmp, m)
            if (!tmp.renameTo(File(dir, id))) throw IOException("could not queue the file")
            return outgoing(id, m)
        } catch (e: Throwable) {
            tmp.deleteRecursively()
            throw e
        }
    }

    fun list(): List<Outgoing> = entries().map { (id, m) -> outgoing(id, m) }

    fun remove(id: String) {
        entries().firstOrNull { it.first == id }?.let { File(dir, it.first).deleteRecursively() }
    }

    /**
     * Uploads everything queued; returns what was sent. A BoxException marks that file as failed and
     * goes on with the next; an IOException (no network, relay busy) stops for a later try.
     */
    fun sendAll(relay: Relay, info: PairingInfo, stopped: () -> Boolean = { false },
                progress: (Outgoing) -> Unit = {}, failed: (Outgoing) -> Unit = {},
                delivered: (Outgoing) -> Unit = {}): List<Outgoing> = synchronized(sending) {
        dir.listFiles { f -> f.name.endsWith(".tmp") && clock() - f.lastModified() > DAY_MS }?.forEach { it.deleteRecursively() }
        val sent = ArrayList<Outgoing>()
        fun done(o: Outgoing) { sent += o; delivered(o) }
        for ((id, m) in entries()) {
            if (m.has("error")) continue
            try {
                if (!sendOne(relay, info, id, m, stopped, progress)) return sent
                if (File(dir, id).exists()) done(outgoing(id, m)) // gone: removed from the list meanwhile
                File(dir, id).deleteRecursively()
            } catch (e: BoxException) {
                m.put("error", e.message)
                if (File(dir, id).exists()) writeMeta(File(dir, id), m)
                failed(outgoing(id, m))
            }
        }
        sent
    }

    private fun sendOne(relay: Relay, info: PairingInfo, id: String, m: JSONObject, stopped: () -> Boolean,
                        progress: (Outgoing) -> Unit): Boolean {
        val here = File(dir, id)
        // parts stored in another mailbox, or long enough ago to expire there, have to go again
        if (m.optString("mailbox") != info.mailboxId || clock() - m.optLong("progress") > 6 * DAY_MS) m.put("sent", 0)
        m.put("mailbox", info.mailboxId)
        val size = m.getLong("size")
        val parts = Box.parts(size)
        val data = File(here, "data")
        if (data.length() != size) throw BoxException("the queued file is damaged")
        RandomAccessFile(data, "r").use { f ->
            for (part in m.optInt("sent") + 1..parts) {
                if (stopped()) return false
                progress(outgoing(id, m))
                f.seek((part - 1L) * Box.PIECE)
                val piece = ByteArray(minOf(Box.PIECE.toLong(), size - (part - 1L) * Box.PIECE).toInt())
                f.readFully(piece)
                Box.put(relay, id, part, Crypto.seal(info.key, Box.aad(info, "laptop", id, part), piece))
                if (!here.exists()) { // removed from the list meanwhile
                    relay.deleteBox("laptop", id)
                    return true
                }
                writeMeta(here, m.put("sent", part).put("progress", clock()))
            }
        }
        val manifest = JSONObject().put("kind", "file").put("name", m.getString("name")).put("size", size)
            .put("parts", parts).put("sha256", Box.sha256(data))
        Box.putManifest(relay, info, id, manifest, clock())
        return true
    }

    private fun outgoing(id: String, m: JSONObject) =
        Outgoing(id, m.getString("name"), m.getLong("size"), m.optInt("sent"), if (m.has("error")) m.getString("error") else null)

    private fun entries(): List<Pair<String, JSONObject>> =
        (dir.listFiles { f -> f.isDirectory && !f.name.endsWith(".tmp") } ?: emptyArray()).mapNotNull {
            try {
                it.name to JSONObject(File(it, "meta.json").readText())
            } catch (e: IOException) {
                null
            } catch (e: JSONException) {
                null
            }
        }.sortedBy { it.second.optLong("added") }

    private fun writeMeta(folder: File, m: JSONObject) = replace(File(folder, "meta.json"), m.toString())

    companion object {
        const val DAY_MS = 24L * 3600 * 1000

        internal fun replace(f: File, text: String) {
            val tmp = File(f.parentFile, f.name + ".new")
            tmp.writeText(text)
            Files.move(tmp.toPath(), f.toPath(), StandardCopyOption.ATOMIC_MOVE, StandardCopyOption.REPLACE_EXISTING)
        }
    }
}

/** Where received things go; an IOException leaves the transfer on the relay for the next round. */
interface BoxSink {
    fun file(data: File, name: String, size: Long)
    fun text(text: String)
    fun damaged()
}

/** Receives what the laptop sent. Unfinished downloads are kept and go on from where they stopped. */
class Inbox(private val dir: File) {
    private val done = File(dir, "done")

    /** Returns how many arrived. */
    @Synchronized
    fun receive(relay: Relay, info: PairingInfo, sink: BoxSink): Int {
        val waiting = relay.listBox("phone")
        dir.mkdirs()
        dir.listFiles { f -> f.name.endsWith(".part") && f.name.removeSuffix(".part") !in waiting }?.forEach { it.delete() }
        var got = 0
        for (id in waiting) {
            if (id in doneIds()) { // received before, but the delete did not get through
                relay.deleteBox("phone", id)
                continue
            }
            val part = File(dir, "$id.part")
            try {
                val m = manifest(info, id, relay.getBox("phone", id, 0))
                if (m.getString("kind") == "text") {
                    sink.text(m.getString("text"))
                } else {
                    download(relay, info, id, m, part)
                    sink.file(part, Box.safeName(m.optString("name")), m.getLong("size"))
                }
                got++
            } catch (e: CryptoException) {
                sink.damaged()
            }
            Outbox.replace(done, (doneIds() + id).takeLast(200).joinToString("\n"))
            part.delete()
            relay.deleteBox("phone", id)
        }
        return got
    }

    private fun doneIds(): List<String> = if (done.exists()) done.readLines().filter { it.isNotEmpty() } else emptyList()

    /** The checked manifest; CryptoException when it can never be read. */
    private fun manifest(info: PairingInfo, id: String, blob: ByteArray?): JSONObject {
        if (blob == null) throw CryptoException("no manifest")
        val body = String(Crypto.openGz(info.key, Box.aad(info, "phone", id, 0), blob), Charsets.UTF_8)
        val ok: Boolean
        val m = try {
            JSONObject(body).also {
                ok = when (it.optString("kind")) {
                    "text" -> it.getString("text").let { t -> t.isNotBlank() && t.length <= 2 * Box.TEXT_MAX }
                    "file" -> it.getLong("size") in 0..Box.MAX_FILE && it.getInt("parts") == Box.parts(it.getLong("size")) &&
                        it.getString("sha256").isNotEmpty()
                    else -> false
                }
            }
        } catch (e: JSONException) {
            throw CryptoException("bad manifest", e)
        }
        if (!ok) throw CryptoException("bad manifest")
        return m
    }

    private fun download(relay: Relay, info: PairingInfo, id: String, m: JSONObject, to: File) {
        val parts = m.getInt("parts")
        RandomAccessFile(to, "rw").use { f ->
            val have = minOf(f.length() / Box.PIECE, parts.toLong()).toInt()
            f.setLength(have.toLong() * Box.PIECE)
            f.seek(f.length())
            for (part in have + 1..parts) {
                val blob = relay.getBox("phone", id, part) ?: throw CryptoException("part $part is missing")
                f.write(Crypto.open(info.key, Box.aad(info, "phone", id, part), blob))
            }
        }
        if (to.length() != m.getLong("size") || Box.sha256(to) != m.getString("sha256")) throw CryptoException("checksum")
    }
}
