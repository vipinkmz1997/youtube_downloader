package com.clipcub.app

import android.content.ContentValues
import android.content.Context
import android.os.Environment
import android.provider.MediaStore
import kotlinx.coroutines.flow.MutableStateFlow
import org.json.JSONArray
import org.json.JSONObject
import java.io.File

data class Settings(
    val wifiOnly: Boolean = false,
    val notify: Boolean = true,
    val connections: Int = 8,
    val appearance: String = "Dark",
    val subtitles: Boolean = false,
    /** Bytes per second, 0 for no limit. */
    val limit: Long = 0,
)

enum class State { WAITING, SCHEDULED, RUNNING, PAUSED, DONE, FAILED }

data class Job(
    val id: String,
    val url: String,
    val title: String,
    val music: Boolean,
    val quality: String,
    val state: State = State.WAITING,
    val percent: Float = 0f,
    val note: String = "",
    val startAt: Long = 0,
    /** Address of the saved file, once finished. */
    val saved: String = "",
)

object Store {
    val settings = MutableStateFlow(Settings())
    val jobs = MutableStateFlow<List<Job>>(emptyList())
    private lateinit var app: Context

    fun load(context: Context) {
        app = context.applicationContext
        val p = app.getSharedPreferences("settings", Context.MODE_PRIVATE)
        settings.value = Settings(
            wifiOnly = p.getBoolean("wifiOnly", false),
            notify = p.getBoolean("notify", true),
            connections = p.getInt("connections", 8),
            appearance = p.getString("appearance", "Dark") ?: "Dark",
            subtitles = p.getBoolean("subtitles", false),
            limit = p.getLong("limit", 0),
        )
        jobs.value = try {
            val list = JSONArray(File(app.filesDir, "jobs.json").readText())
            (0 until list.length()).map { read(list.getJSONObject(it)) }
        } catch (e: Exception) {
            emptyList()
        }
    }

    fun change(next: Settings) {
        settings.value = next
        app.getSharedPreferences("settings", Context.MODE_PRIVATE).edit()
            .putBoolean("wifiOnly", next.wifiOnly)
            .putBoolean("notify", next.notify)
            .putInt("connections", next.connections)
            .putString("appearance", next.appearance)
            .putBoolean("subtitles", next.subtitles)
            .putLong("limit", next.limit)
            .apply()
    }

    fun save() {
        val list = JSONArray()
        jobs.value.forEach { list.put(write(it)) }
        val temp = File(app.filesDir, "jobs.tmp")
        temp.writeText(list.toString())
        temp.renameTo(File(app.filesDir, "jobs.json"))
    }

    private fun write(j: Job) = JSONObject()
        .put("id", j.id).put("url", j.url).put("title", j.title)
        .put("music", j.music).put("quality", j.quality).put("state", j.state.name)
        .put("percent", j.percent.toDouble()).put("note", j.note)
        .put("startAt", j.startAt).put("saved", j.saved)

    private fun read(o: JSONObject): Job {
        var state = State.valueOf(o.getString("state"))
        // whatever was running when the app closed comes back paused
        if (state == State.RUNNING || state == State.WAITING) state = State.PAUSED
        return Job(
            o.getString("id"), o.getString("url"), o.getString("title"),
            o.getBoolean("music"), o.getString("quality"), state,
            o.getDouble("percent").toFloat(), if (state == State.PAUSED) "" else o.getString("note"),
            o.getLong("startAt"), o.getString("saved"),
        )
    }

    fun workDir(id: String) = File(app.filesDir, "work/$id").apply { mkdirs() }

    /** Moves a finished file into Downloads/Clipcub and returns its address. */
    fun publish(file: File): String {
        val mime = when (file.extension.lowercase()) {
            "mp4" -> "video/mp4"
            "mkv" -> "video/x-matroska"
            "webm" -> "video/webm"
            "mp3" -> "audio/mpeg"
            "m4a" -> "audio/mp4"
            else -> "application/octet-stream"
        }
        val resolver = app.contentResolver
        val values = ContentValues().apply {
            put(MediaStore.MediaColumns.DISPLAY_NAME, file.name)
            put(MediaStore.MediaColumns.MIME_TYPE, mime)
            put(MediaStore.MediaColumns.RELATIVE_PATH, Environment.DIRECTORY_DOWNLOADS + "/Clipcub")
            put(MediaStore.MediaColumns.IS_PENDING, 1)
        }
        val uri = resolver.insert(MediaStore.Downloads.EXTERNAL_CONTENT_URI, values)
            ?: error("Could not create the file in Downloads")
        try {
            resolver.openOutputStream(uri)!!.use { out -> file.inputStream().use { it.copyTo(out) } }
        } catch (e: Exception) {
            resolver.delete(uri, null, null)
            throw e
        }
        resolver.update(uri, ContentValues().apply { put(MediaStore.MediaColumns.IS_PENDING, 0) }, null, null)
        file.delete()
        return uri.toString()
    }
}
