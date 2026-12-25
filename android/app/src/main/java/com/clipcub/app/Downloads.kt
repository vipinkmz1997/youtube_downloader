package com.clipcub.app

import android.content.Context
import android.net.ConnectivityManager
import android.net.Network
import android.net.NetworkCapabilities
import kotlinx.coroutines.CoroutineScope
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.SupervisorJob
import kotlinx.coroutines.delay
import kotlinx.coroutines.flow.update
import kotlinx.coroutines.launch
import kotlinx.coroutines.withContext
import java.util.UUID

/** The queue. Every function here is called on the main thread. */
object Downloads {
    private const val AT_ONCE = 2
    private val scope = CoroutineScope(SupervisorJob() + Dispatchers.Main.immediate)

    /** Job id to process id, for every worker that has not ended yet. */
    private val workers = HashMap<String, String>()

    /** Workers that were told to stop, and the state their job should be left in. */
    private val stopping = HashMap<String, State>()
    private var attempt = 0
    private lateinit var app: Context

    fun start(context: Context) {
        app = context.applicationContext
        val network = app.getSystemService(ConnectivityManager::class.java)
        network.registerDefaultNetworkCallback(object : ConnectivityManager.NetworkCallback() {
            override fun onCapabilitiesChanged(n: Network, c: NetworkCapabilities) {
                scope.launch { pump() }
            }
        })
        scope.launch {
            while (true) {
                delay(15_000)
                pump()
            }
        }
    }

    val busy: Boolean
        get() = Store.jobs.value.any {
            it.state == State.RUNNING || it.state == State.WAITING || it.state == State.SCHEDULED
        }

    fun add(url: String, title: String, music: Boolean, quality: String, startAt: Long = 0) {
        val state = if (startAt > System.currentTimeMillis()) State.SCHEDULED else State.WAITING
        val job = Job(UUID.randomUUID().toString(), url, title, music, quality, state, startAt = startAt)
        Store.jobs.update { listOf(job) + it }
        Store.save()
        DownloadService.wake(app)
        pump()
    }

    fun pause(id: String) {
        halt(id, State.PAUSED)
        set(id) { it.copy(state = State.PAUSED, note = "") }
        Store.save()
        pump()
    }

    fun resume(id: String) {
        set(id) { it.copy(state = State.WAITING, note = "") }
        Store.save()
        DownloadService.wake(app)
        pump()
    }

    /** Takes a job off the list. A finished file stays in Downloads. */
    fun remove(id: String) {
        halt(id, State.PAUSED)
        Store.jobs.update { list -> list.filter { it.id != id } }
        Store.save()
        if (id !in workers) Store.workDir(id).deleteRecursively()
        pump()
    }

    fun setLimit(limit: Long) {
        Store.change(Store.settings.value.copy(limit = limit))
        // restart what is running so the new limit applies; partial files are kept
        workers.keys.toList().forEach { halt(it, State.WAITING) }
        pump()
    }

    private fun halt(id: String, leaveAs: State) {
        val process = workers[id] ?: return
        stopping[id] = leaveAs
        Engine.stop(process)
    }

    private fun set(id: String, change: (Job) -> Job) {
        Store.jobs.update { list -> list.map { if (it.id == id) change(it) else it } }
    }

    private fun metered() =
        app.getSystemService(ConnectivityManager::class.java).isActiveNetworkMetered

    fun pump() {
        val now = System.currentTimeMillis()
        Store.jobs.value.filter { it.state == State.SCHEDULED && it.startAt <= now }
            .forEach { job -> set(job.id) { it.copy(state = State.WAITING) } }

        val settings = Store.settings.value
        if (settings.wifiOnly && metered()) {
            workers.keys.toList().forEach { halt(it, State.WAITING) }
            Store.jobs.value.filter { it.state == State.WAITING || it.state == State.RUNNING }
                .forEach { job -> set(job.id) { it.copy(state = State.WAITING, note = "Waiting for Wi-Fi") } }
            return
        }
        // with a speed limit only one runs at a time, so the limit is the total
        val room = (if (settings.limit > 0) 1 else AT_ONCE) - workers.size
        Store.jobs.value.asReversed()
            .filter { it.state == State.WAITING && it.id !in workers }
            .take(room.coerceAtLeast(0))
            .forEach(::run)
    }

    private fun run(job: Job) {
        val process = "${job.id}-${++attempt}"
        workers[job.id] = process
        set(job.id) { it.copy(state = State.RUNNING, note = "Starting…") }
        val s = Store.settings.value
        val options = Options(job.music, job.quality, s.connections, s.subtitles, s.limit)
        scope.launch {
            var failure: String? = null
            var saved = ""
            try {
                saved = withContext(Dispatchers.IO) {
                    Engine.awaitReady()
                    if (job.id in stopping) return@withContext ""
                    val dir = Store.workDir(job.id)
                    Engine.download(job.url, dir, process, options) { percent, line ->
                        scope.launch { progress(job.id, process, percent, line) }
                    }
                    val files = dir.listFiles().orEmpty().filter {
                        it.isFile && it.extension.lowercase() in setOf("mp4", "mkv", "webm", "mp3", "m4a")
                    }
                    check(files.isNotEmpty()) { "Nothing was downloaded from this link" }
                    files.map { Store.publish(it) }.first()
                }
            } catch (e: Exception) {
                failure = e.message?.lines()?.lastOrNull { it.startsWith("ERROR") }
                    ?.removePrefix("ERROR:")?.trim()
                    ?: e.message?.lines()?.lastOrNull { it.isNotBlank() }
                    ?: "Download failed"
            }
            finish(job.id, saved, failure)
        }
    }

    private fun progress(id: String, process: String, percent: Float, line: String) {
        if (workers[id] != process) return
        if (id in stopping) {
            // asked to stop before the process existed
            Engine.stop(process)
            return
        }
        val speed = Regex("""at\s+([\d.]+\w+/s)""").find(line)?.groupValues?.get(1)
        val left = Regex("""ETA\s+([\d:]+)""").find(line)?.groupValues?.get(1)
        set(id) {
            when {
                line.startsWith("[Merger]") || line.startsWith("[ExtractAudio]") ->
                    it.copy(percent = 100f, note = "Finishing up…")
                speed != null -> it.copy(
                    percent = percent.coerceIn(0f, 100f),
                    note = listOfNotNull("${percent.toInt()}%", speed, left?.let { t -> "$t left" })
                        .joinToString(" · "),
                )
                else -> it
            }
        }
    }

    private fun finish(id: String, saved: String, failure: String?) {
        workers.remove(id)
        val leaveAs = stopping.remove(id)
        val job = Store.jobs.value.firstOrNull { it.id == id }
        if (job == null) {
            Store.workDir(id).deleteRecursively()
        } else if (saved.isNotEmpty()) {
            set(id) { it.copy(state = State.DONE, percent = 100f, note = "", saved = saved) }
            Store.workDir(id).deleteRecursively()
            if (Store.settings.value.notify) DownloadService.finished(app, job.title)
        } else if (leaveAs != null) {
            // paused or waiting again; the job may already have been resumed
            if (job.state == State.RUNNING) set(id) { it.copy(state = leaveAs, note = "") }
        } else {
            set(id) { it.copy(state = State.FAILED, note = failure ?: "Download failed") }
        }
        Store.save()
        pump()
    }
}
