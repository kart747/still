package dev.timetrack.app.engine

import java.io.File
import java.nio.file.Files
import org.junit.After
import org.junit.Assert.assertEquals
import org.junit.Assert.assertTrue
import org.junit.Test

class ChatLogTest {
    private val dir: File = Files.createTempDirectory("chat").toFile()
    private val file = File(dir, "chat.json")
    private val log = ChatLog(file)

    @After
    fun cleanup() { dir.deleteRecursively() }

    private fun mine(id: String) = ChatItem(id, mine = true, file = false, body = "b$id", atMs = 1)

    @Test
    fun survivesARestartAndAddsOnce() {
        val got = ChatItem("x", mine = false, file = true, body = "फोटो.jpg", atMs = 5, size = 9, uri = "content://a", mime = "image/jpeg")
        log.add(mine("a"))
        log.add(mine("a"))
        log.add(got)
        assertEquals(listOf(mine("a"), got), ChatLog(file).all())
        assertTrue(got.received)
        log.remove("a")
        assertEquals(listOf(got), ChatLog(file).all())
    }

    @Test
    fun ticksOnlyWhatWasAskedAboutAndIsGone() {
        log.add(mine("a"))
        log.add(mine("b"))
        val asked = log.waiting()
        log.add(mine("c")) // sent while the relay was being asked
        log.markReceived(asked, listOf("b"))
        assertEquals(setOf("b", "c"), log.waiting())
    }

    @Test
    fun keepsTheNewest500AndABrokenFileStartsEmpty() {
        for (i in 1..503) log.add(mine("$i"))
        assertEquals(500, log.all().size)
        assertEquals("4", log.all().first().id)
        file.writeText("{broken")
        assertTrue(ChatLog(file).all().isEmpty())
    }
}
