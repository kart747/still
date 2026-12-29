package dev.timetrack.app.engine

import java.io.File
import java.io.IOException
import java.nio.file.Files
import org.json.JSONArray
import org.json.JSONObject
import org.junit.After
import org.junit.Assert.assertArrayEquals
import org.junit.Assert.assertEquals
import org.junit.Assert.assertNull
import org.junit.Assert.assertThrows
import org.junit.Assert.assertTrue
import org.junit.Test

class BoxTest {
    private val dir: File = Files.createTempDirectory("box").toFile()
    private val info = PairingInfo("https://r.example", "ab".repeat(16), "T".repeat(43), ByteArray(32) { it.toByte() })
    private val relay = FakeRelay(info)
    private var now = 1_800_000_000_000L
    private val outbox = Outbox(File(dir, "out")) { now++ }
    private val inbox = Inbox(File(dir, "in"))
    private val files = ArrayList<Pair<String, ByteArray>>()
    private val texts = ArrayList<String>()
    private var damaged = 0
    private var sinkFails = false
    private val sink = object : BoxSink {
        override fun file(data: File, name: String, size: Long) {
            if (sinkFails) throw IOException("disk full")
            files += name to data.readBytes()
        }
        override fun text(text: String) { texts += text }
        override fun damaged() { damaged++ }
    }

    @After
    fun cleanup() { dir.deleteRecursively() }

    private fun bytes(n: Int) = ByteArray(n) { (it * 31).toByte() }

    private fun manifest(id: String): JSONObject =
        JSONObject(String(Crypto.openGz(info.key, Box.aad(info, "laptop", id, 0), relay.box.getValue(Triple("laptop", id, 0)))))

    /** What the laptop would have stored for the phone. */
    private fun fromLaptop(data: ByteArray, name: String = "a.pdf", id: String = Box.newId(), change: JSONObject.() -> Unit = {}): String {
        val f = File(dir, "src").apply { writeBytes(data) }
        val n = Box.parts(data.size.toLong())
        for (p in 1..n) {
            val piece = data.copyOfRange((p - 1) * Box.PIECE, minOf(p * Box.PIECE, data.size))
            relay.box[Triple("phone", id, p)] = Crypto.seal(info.key, Box.aad(info, "phone", id, p), piece)
        }
        val m = JSONObject().put("v", 1).put("kind", "file").put("name", name).put("size", data.size).put("parts", n)
            .put("sha256", Box.sha256(f)).put("sent_ms", now).apply(change)
        relay.box[Triple("phone", id, 0)] = Crypto.sealGz(info.key, Box.aad(info, "phone", id, 0), m.toString().toByteArray())
        return id
    }

    @Test
    fun sendsAFileInPartsWithTheManifestLast() {
        val data = bytes(Box.PIECE * 2 + 5)
        outbox.add("IMG 1.jpg", data.inputStream())
        assertEquals(listOf("IMG 1.jpg"), outbox.sendAll(relay, info).map { it.name })
        assertEquals(listOf(1, 2, 3, 0), relay.boxPuts)
        assertTrue(relay.box.values.all { it.size <= 1_048_576 })
        val m = manifest(relay.listBox("laptop").single())
        assertEquals(data.size, m.getInt("size"))
        assertEquals(3, m.getInt("parts"))
        assertTrue(outbox.list().isEmpty())
        assertEquals(0, File(dir, "out").listFiles()!!.size)
    }

    @Test
    fun anInterruptedUploadGoesOnFromItsLastPart() {
        outbox.add("v.mp4", bytes(Box.PIECE * 3).inputStream())
        relay.failBoxAfter = 2
        assertThrows(IOException::class.java) { outbox.sendAll(relay, info) }
        assertEquals(66, outbox.list().single().percent)
        relay.failBoxAfter = Int.MAX_VALUE
        Outbox(File(dir, "out")) { now }.sendAll(relay, info) // as after an app restart
        assertEquals(listOf(1, 2, 3, 0), relay.boxPuts)
    }

    @Test
    fun aNewPairingStartsTheUploadAgain() {
        outbox.add("v.mp4", bytes(Box.PIECE * 2).inputStream())
        relay.failBoxAfter = 1
        assertThrows(IOException::class.java) { outbox.sendAll(relay, info) }
        val other = PairingInfo(info.relayUrl, "cd".repeat(16), info.token, info.key)
        val fresh = FakeRelay(other)
        outbox.sendAll(fresh, other)
        assertEquals(listOf(1, 2, 0), fresh.boxPuts)
    }

    @Test
    fun aRefusedFileIsKeptWithItsReasonAndDoesNotBlockTheNext() {
        val refusing = object : Relay by relay {
            var first = true
            override fun putBox(to: String, id: String, part: Int, blob: ByteArray): Int {
                if (first) { first = false; throw RelayStatusException(507, "full") }
                return relay.putBox(to, id, part, blob)
            }
        }
        outbox.add("one", bytes(3).inputStream())
        outbox.add("two", bytes(3).inputStream())
        assertEquals(listOf("two"), outbox.sendAll(refusing, info).map { it.name })
        val left = outbox.list().single()
        assertTrue(left.error!!.contains("waiting"))
        assertTrue(outbox.sendAll(relay, info).isEmpty())
        outbox.remove(left.id)
        assertTrue(outbox.list().isEmpty())
        outbox.remove("..") // only ids that are listed can be removed
        assertTrue(dir.exists())
    }

    @Test
    fun anOversizedFileIsRefusedAndLeavesNothing() {
        val endless = object : java.io.InputStream() {
            override fun read() = 0
            override fun read(b: ByteArray, off: Int, len: Int) = len
        }
        assertThrows(BoxException::class.java) { outbox.add("big", endless) }
        assertEquals(0, File(dir, "out").listFiles()!!.size)
    }

    @Test
    fun textReportsWhetherTheLaptopHeard() {
        assertEquals(1, Box.sendText(relay, info, "hi", now))
        relay.listeners = 0
        assertEquals(0, Box.sendText(relay, info, "hi", now))
        assertEquals("text", manifest(relay.listBox("laptop").first()).getString("kind"))
        assertThrows(BoxException::class.java) { Box.sendText(relay, info, " ", now) }
    }

    @Test
    fun receivesFilesAndText() {
        val data = bytes(Box.PIECE + 1)
        fromLaptop(data, "../../x/r\u202e.pdf")
        fromLaptop(ByteArray(0), "empty.txt")
        fromLaptop(ByteArray(0)) { put("kind", "text").put("text", "hello") }
        assertEquals(3, inbox.receive(relay, info, sink))
        assertEquals(listOf("r.pdf", "empty.txt"), files.map { it.first })
        assertArrayEquals(data, files[0].second)
        assertEquals(listOf("hello"), texts)
        assertTrue(relay.box.isEmpty())
        assertEquals(listOf("done"), File(dir, "in").list()!!.toList())
    }

    @Test
    fun anInterruptedDownloadGoesOnAndAFullDiskLosesNothing() {
        fromLaptop(bytes(Box.PIECE * 3))
        relay.failBoxAfter = 1
        assertThrows(IOException::class.java) { inbox.receive(relay, info, sink) }
        relay.failBoxAfter = Int.MAX_VALUE
        sinkFails = true
        assertThrows(IOException::class.java) { inbox.receive(relay, info, sink) }
        sinkFails = false
        assertEquals(1, inbox.receive(relay, info, sink))
        assertEquals(listOf(1, 2, 3), relay.boxGets)
        assertArrayEquals(bytes(Box.PIECE * 3), files.single().second)
    }

    @Test
    fun aLostDeleteDoesNotDeliverTwice() {
        val id = fromLaptop(bytes(9))
        val kept = HashMap(relay.box)
        inbox.receive(relay, info, sink)
        relay.box.putAll(kept)
        assertEquals(0, inbox.receive(relay, info, sink))
        assertEquals(1, files.size)
        assertNull(relay.box[Triple("phone", id, 0)])
    }

    @Test
    fun damagedTransfersAreDroppedWithoutBlocking() {
        val bad = fromLaptop(bytes(9))
        relay.box[Triple("phone", bad, 1)] = ByteArray(60) { 1 }
        fromLaptop(bytes(9)) { put("sha256", "0") }
        fromLaptop(bytes(9)) { put("size", 1L shl 50) }
        fromLaptop(bytes(9)) { remove("kind") }
        fromLaptop(bytes(9), "ok.txt")
        assertEquals(1, inbox.receive(relay, info, sink))
        assertEquals(4, damaged)
        assertEquals("ok.txt", files.single().first)
        assertTrue(relay.box.isEmpty())
    }

    @Test
    fun safeNames() {
        for ((name, safe) in listOf("../../.bashrc" to "bashrc", "C:\\x\\evil.exe" to "evil.exe", ".." to "file", null to "file",
            "a\nb.txt" to "ab.txt", "NUL.txt" to "_NUL.txt", "what?.png" to "what_.png")) assertEquals(safe, Box.safeName(name))
        assertTrue(Box.safeName("😀".repeat(200) + ".jpg").let { it.endsWith("😀.jpg") && it.toByteArray().size <= 200 })
    }

    /** Leaves a real sealed file for tests/test_phone_app_interop.py to receive with the laptop's code. */
    @Test
    fun writesInteropBoxForPython() {
        outbox.add("फोटो.jpg", bytes(Box.PIECE + 10).inputStream())
        outbox.sendAll(relay, info)
        val out = File("../../build/interop/box.json")
        out.parentFile.mkdirs()
        out.writeText(JSONObject().put("key_b64u", Crypto.b64u(info.key)).put("mailbox_id", info.mailboxId)
            .put("parts", JSONArray(relay.box.map { (k, v) ->
                JSONObject().put("id", k.second).put("part", k.third).put("blob_b64u", Crypto.b64u(v))
            })).toString())
    }

    /** protocol/box_sample.json was sealed by the laptop's code. */
    @Test
    fun opensWhatTheLaptopSealed() {
        val s = JSONObject(File("../../../protocol/box_sample.json").readText())
        val theirs = PairingInfo("https://r.example", s.getString("mailbox_id"), "T".repeat(43), Crypto.unb64u(s.getString("key_b64u")))
        val parts = s.getJSONArray("parts")
        for (i in 0 until parts.length()) parts.getJSONObject(i).let {
            relay.box[Triple("phone", it.getString("id"), it.getInt("part"))] = Crypto.unb64u(it.getString("blob_b64u"))
        }
        assertEquals(2, inbox.receive(relay, theirs, sink))
        assertEquals("नोट्स.txt", files.single().first)
        assertEquals("from the laptop\n", String(files.single().second))
        assertEquals(listOf("https://example.com/ਪੰਜਾਬੀ"), texts)
    }
}
