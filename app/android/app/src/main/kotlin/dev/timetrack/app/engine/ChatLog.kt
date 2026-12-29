package dev.timetrack.app.engine

import java.io.File
import java.io.IOException
import org.json.JSONArray
import org.json.JSONException
import org.json.JSONObject

/** One thing that went between phone and laptop. `body` is the text, or the file's name. */
data class ChatItem(
    val id: String, val mine: Boolean, val file: Boolean, val body: String, val atMs: Long,
    val size: Long = 0, val uri: String? = null, val mime: String? = null, val received: Boolean = !mine,
) {
    fun toMap(): Map<String, Any?> = mapOf("id" to id, "mine" to mine, "file" to file, "body" to body, "at" to atMs,
        "size" to size, "received" to received, "canOpen" to (uri != null))

    fun toJson(): JSONObject = JSONObject().put("id", id).put("mine", mine).put("file", file).put("body", body)
        .put("at", atMs).put("size", size).put("received", received).putOpt("uri", uri).putOpt("mime", mime)

    companion object {
        fun of(j: JSONObject) = ChatItem(j.getString("id"), j.getBoolean("mine"), j.getBoolean("file"), j.getString("body"),
            j.getLong("at"), j.optLong("size"), if (j.has("uri")) j.getString("uri") else null,
            if (j.has("mime")) j.getString("mime") else null, j.optBoolean("received"))
    }
}

/** The phone's own history of the chat with the laptop: the newest 500 entries, oldest first. */
class ChatLog(private val f: File) {
    private var items: List<ChatItem>? = null

    @Synchronized
    fun all(): List<ChatItem> = items ?: read().also { items = it }

    @Synchronized
    fun add(item: ChatItem) {
        if (all().none { it.id == item.id }) save(all() + item)
    }

    @Synchronized
    fun remove(id: String) = save(all().filter { it.id != id })

    /** Ids this phone sent that the laptop has not taken yet. */
    fun waiting(): Set<String> = all().filter { it.mine && !it.received }.map { it.id }.toSet()

    /** Whatever of `asked` the relay no longer holds has been taken by the laptop. */
    @Synchronized
    fun markReceived(asked: Set<String>, held: Collection<String>) {
        val taken = asked - held.toSet()
        if (taken.isNotEmpty()) save(all().map { if (it.id in taken) it.copy(received = true) else it })
    }

    private fun save(list: List<ChatItem>) {
        val kept = list.takeLast(KEEP)
        f.parentFile?.mkdirs()
        Outbox.replace(f, JSONArray(kept.map { it.toJson() }).toString())
        items = kept
    }

    private fun read(): List<ChatItem> = try {
        if (!f.exists()) emptyList() else JSONArray(f.readText()).let { a -> (0 until a.length()).map { ChatItem.of(a.getJSONObject(it)) } }
    } catch (e: IOException) {
        emptyList()
    } catch (e: JSONException) {
        emptyList()
    }

    private companion object { const val KEEP = 500 }
}
