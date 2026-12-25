package com.clipcub.app

import android.content.Context
import com.yausername.ffmpeg.FFmpeg
import com.yausername.youtubedl_android.YoutubeDL
import com.yausername.youtubedl_android.YoutubeDLRequest
import kotlinx.coroutines.CompletableDeferred
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.withContext
import java.io.File

data class Details(val title: String, val seconds: Int)

data class Options(
    val music: Boolean,
    val quality: String,
    val connections: Int,
    val subtitles: Boolean,
    /** Bytes per second, 0 for no limit. */
    val limit: Long,
)

/** The only file that talks to the download engine. */
object Engine {
    private val ready = CompletableDeferred<Boolean>()

    suspend fun start(context: Context) = withContext(Dispatchers.IO) {
        try {
            YoutubeDL.getInstance().init(context)
            FFmpeg.getInstance().init(context)
            // sites change often, so refresh the engine once a day
            val prefs = context.getSharedPreferences("engine", Context.MODE_PRIVATE)
            if (System.currentTimeMillis() - prefs.getLong("checked", 0) > 86_400_000L) {
                if (update(context) != null) {
                    prefs.edit().putLong("checked", System.currentTimeMillis()).apply()
                }
            }
            ready.complete(true)
        } catch (e: Exception) {
            ready.complete(false)
        }
    }

    suspend fun awaitReady() {
        check(ready.await()) { "The download engine could not start. Reinstall the app." }
    }

    /** Returns a short result for the user, or null if the check failed. */
    fun update(context: Context): String? = try {
        val status = YoutubeDL.getInstance().updateYoutubeDL(context)
        if (status == YoutubeDL.UpdateStatus.DONE) "Engine updated" else "Engine is up to date"
    } catch (e: Exception) {
        null
    }

    suspend fun details(url: String): Details = withContext(Dispatchers.IO) {
        awaitReady()
        val request = YoutubeDLRequest(url)
        request.addOption("--no-playlist")
        val info = YoutubeDL.getInstance().getInfo(request)
        Details(info.title ?: url, info.duration)
    }

    fun download(
        url: String,
        dir: File,
        processId: String,
        options: Options,
        onLine: (percent: Float, line: String) -> Unit,
    ) {
        val request = YoutubeDLRequest(url)
        request.addOption("-o", File(dir, "%(title).80B [%(id)s].%(ext)s").absolutePath)
        request.addOption("--no-playlist")
        request.addOption("--no-mtime")
        request.addOption("--continue")
        request.addOption("--concurrent-fragments", options.connections)
        if (options.limit > 0) request.addOption("--limit-rate", options.limit)
        if (options.music) {
            request.addOption("-x")
            request.addOption("--audio-format", "mp3")
            request.addOption("--audio-quality", options.quality.substringBefore(' ') + "K")
            request.addOption("--embed-metadata")
        } else {
            val h = options.quality.removeSuffix("p").toIntOrNull()?.let { "[height<=$it]" } ?: ""
            request.addOption("-f", "bv*$h+ba/b$h/b")
            // highest resolution first; H.264 and AAC only when they are just as sharp
            request.addOption("-S", "res,fps,vcodec:h264,acodec:aac")
            request.addOption("--merge-output-format", "mp4")
            if (options.subtitles) {
                request.addOption("--sub-langs", "en.*,-live_chat")
                request.addOption("--embed-subs")
            }
        }
        YoutubeDL.getInstance().execute(request, processId) { percent, _, line ->
            onLine(percent, line)
        }
    }

    fun stop(processId: String) {
        YoutubeDL.getInstance().destroyProcessById(processId)
    }
}
