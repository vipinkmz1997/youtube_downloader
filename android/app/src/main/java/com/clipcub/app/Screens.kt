package com.clipcub.app

import android.app.TimePickerDialog
import android.content.ActivityNotFoundException
import android.content.ClipboardManager
import android.content.Context
import android.content.Intent
import android.net.Uri
import android.text.format.DateFormat
import android.text.format.Formatter
import android.widget.Toast
import androidx.compose.foundation.BorderStroke
import androidx.compose.foundation.background
import androidx.compose.foundation.clickable
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.ColumnScope
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.Spacer
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.height
import androidx.compose.foundation.layout.navigationBarsPadding
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.size
import androidx.compose.foundation.layout.width
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.foundation.verticalScroll
import androidx.compose.material3.Button
import androidx.compose.material3.DropdownMenu
import androidx.compose.material3.DropdownMenuItem
import androidx.compose.material3.ExperimentalMaterial3Api
import androidx.compose.material3.Icon
import androidx.compose.material3.IconButton
import androidx.compose.material3.LinearProgressIndicator
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.ModalBottomSheet
import androidx.compose.material3.NavigationBar
import androidx.compose.material3.NavigationBarItem
import androidx.compose.material3.OutlinedButton
import androidx.compose.material3.OutlinedTextField
import androidx.compose.material3.Scaffold
import androidx.compose.material3.Surface
import androidx.compose.material3.Switch
import androidx.compose.material3.Text
import androidx.compose.material3.TextButton
import androidx.compose.material3.rememberModalBottomSheetState
import androidx.compose.runtime.Composable
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.collectAsState
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableIntStateOf
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.rememberCoroutineScope
import androidx.compose.runtime.saveable.rememberSaveable
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.platform.LocalContext
import androidx.compose.ui.res.painterResource
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.text.style.TextAlign
import androidx.compose.ui.text.style.TextOverflow
import androidx.compose.ui.unit.dp
import androidx.compose.ui.unit.sp
import kotlinx.coroutines.CancellationException
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.delay
import kotlinx.coroutines.launch
import kotlinx.coroutines.withContext
import java.util.Calendar
import java.util.Date
import java.net.URL
import androidx.compose.ui.text.input.ImeAction
import androidx.compose.ui.platform.LocalSoftwareKeyboardController
import androidx.compose.ui.layout.ContentScale
import androidx.compose.ui.graphics.asImageBitmap
import androidx.compose.ui.graphics.ImageBitmap
import androidx.compose.ui.draw.clip
import androidx.compose.runtime.produceState
import androidx.compose.foundation.text.KeyboardOptions
import androidx.compose.foundation.text.KeyboardActions
import androidx.compose.foundation.Image
import android.graphics.BitmapFactory

private val VIDEO = listOf("Best", "2160p", "1440p", "1080p", "720p", "480p")
private val MUSIC = listOf("320 kbps", "192 kbps", "128 kbps")
private val SPEEDS = listOf(
    "No limit" to 0L,
    "5 MB/s" to (5L shl 20),
    "2 MB/s" to (2L shl 20),
    "1 MB/s" to (1L shl 20),
    "500 KB/s" to (500L shl 10),
)

private val TABS = listOf(
    "Download" to R.drawable.ic_download,
    "Queue" to R.drawable.ic_queue,
    "History" to R.drawable.ic_history,
    "Settings" to R.drawable.ic_settings,
)

@Composable
fun MainScreen() {
    var tab by rememberSaveable { mutableIntStateOf(0) }
    Scaffold(
        bottomBar = {
            NavigationBar {
                TABS.forEachIndexed { i, (name, icon) ->
                    NavigationBarItem(
                        selected = tab == i,
                        onClick = { tab = i },
                        icon = { Icon(painterResource(icon), null) },
                        label = { Text(name) },
                    )
                }
            }
        },
    ) { inner ->
        Column(
            Modifier.fillMaxSize().padding(inner).verticalScroll(rememberScrollState()).padding(16.dp),
            verticalArrangement = Arrangement.spacedBy(12.dp),
        ) {
            Text(if (tab == 0) "Clipcub" else TABS[tab].first, fontSize = 24.sp, fontWeight = FontWeight.Medium)
            when (tab) {
                0 -> DownloadTab(onAdded = { tab = 1 })
                1 -> QueueTab()
                2 -> HistoryTab()
                else -> SettingsTab()
            }
        }
    }
}

@Composable
private fun Card(modifier: Modifier = Modifier, content: @Composable ColumnScope.() -> Unit) {
    Surface(
        modifier = modifier.fillMaxWidth(),
        shape = RoundedCornerShape(16.dp),
        color = MaterialTheme.colorScheme.surface,
        border = BorderStroke(1.dp, MaterialTheme.colorScheme.outlineVariant),
    ) { Column(Modifier.padding(14.dp), verticalArrangement = Arrangement.spacedBy(8.dp), content = content) }
}

@Composable
private fun Muted(text: String, modifier: Modifier = Modifier) {
    Text(text, modifier, fontSize = 13.sp, color = MaterialTheme.colorScheme.onSurfaceVariant)
}

@Composable
private fun <T> Choice(value: T, options: List<T>, label: (T) -> String, onPick: (T) -> Unit) {
    var open by remember { mutableStateOf(false) }
    Box {
        TextButton(onClick = { open = true }) {
            Text(label(value) + "  ▾", color = MaterialTheme.colorScheme.secondary)
        }
        DropdownMenu(expanded = open, onDismissRequest = { open = false }) {
            options.forEach {
                DropdownMenuItem(text = { Text(label(it)) }, onClick = { open = false; onPick(it) })
            }
        }
    }
}

@Composable
private fun Line(label: String, end: @Composable () -> Unit) {
    Row(Modifier.fillMaxWidth(), verticalAlignment = Alignment.CenterVertically) {
        Text(label, Modifier.weight(1f))
        end()
    }
}

/** Title and length of a link, the Video or Music choice and the quality: shared by two screens. */
private class Picker(val title: String?, val music: Boolean, val quality: String)

@Composable
private fun picker(url: String?): Picker {
    val context = LocalContext.current
    var details by remember(url) { mutableStateOf<Details?>(null) }
    var message by remember(url) { mutableStateOf("") }
    var quick by remember(url) { mutableStateOf<String?>(null) }
    var music by rememberSaveable { mutableStateOf(false) }
    var video by rememberSaveable { mutableStateOf("Best") }
    var audio by rememberSaveable { mutableStateOf("192 kbps") }

    LaunchedEffect(url) {
        if (url == null) return@LaunchedEffect
        delay(300)
        quick = Engine.quickTitle(url)
    }
    LaunchedEffect(url) {
        if (url == null) return@LaunchedEffect
        delay(300)
        message = "Getting qualities and size…"
        try {
            details = Engine.details(url)
            message = ""
        } catch (e: CancellationException) {
            throw e
        } catch (e: Exception) {
            message = "Couldn't read the details. You can still try to download it."
        }
    }

    if (url != null) {
        Card {
            Row(verticalAlignment = Alignment.CenterVertically) {
                Box(
                    Modifier.size(56.dp, 40.dp).background(MaterialTheme.colorScheme.surfaceVariant, RoundedCornerShape(8.dp)),
                    contentAlignment = Alignment.Center,
                ) { Icon(painterResource(R.drawable.ic_play), null, tint = MaterialTheme.colorScheme.secondary) }
                Spacer(Modifier.width(12.dp))
                Column(Modifier.weight(1f)) {
                    Text(details?.title ?: quick ?: url, maxLines = 2, overflow = TextOverflow.Ellipsis)
                    val d = details
                    if (d != null && d.seconds > 0) Muted("%d:%02d".format(d.seconds / 60, d.seconds % 60))
                    if (message.isNotEmpty()) Muted(message)
                }
            }
        }
    }
    Row(horizontalArrangement = Arrangement.spacedBy(8.dp)) {
        listOf("Video" to false, "Music" to true).forEach { (name, value) ->
            val on = music == value
            Surface(
                modifier = Modifier.weight(1f).clickable { music = value },
                shape = RoundedCornerShape(12.dp),
                color = if (on) MaterialTheme.colorScheme.secondaryContainer else MaterialTheme.colorScheme.surfaceVariant,
                contentColor = if (on) MaterialTheme.colorScheme.onSecondaryContainer else MaterialTheme.colorScheme.onSurface,
            ) { Text(name, Modifier.padding(12.dp), textAlign = TextAlign.Center) }
        }
    }
    Card {
        Line("Quality") {
            if (music) Choice(audio, MUSIC, { it }) { audio = it }
            else Choice(video, VIDEO, { it }) { video = it }
        }
        details?.let { d ->
            val size = d.size(music, if (music) audio else video)
            Line("Size") {
                Muted(
                    if (size == null) "Not given by the site"
                    else "About " + Formatter.formatShortFileSize(context, size.bytes) +
                        if (size.height > 0) " · ${size.height}p" else ""
                )
            }
        }
    }
    return Picker(details?.title ?: quick, music, if (music) audio else video)
}

@Composable
private fun DownloadTab(onAdded: () -> Unit) {
    val context = LocalContext.current
    var text by rememberSaveable { mutableStateOf("") }
    val url = findLink(text)
    val scope = rememberCoroutineScope()
    val keyboard = LocalSoftwareKeyboardController.current

    fun search() {
        val words = text.trim()
        if (words.isEmpty() || url != null || Search.busy) return
        keyboard?.hide()
        Search.busy = true
        Search.message = "Searching…"
        Search.results = emptyList()
        scope.launch {
            try {
                Search.results = Engine.search(words)
                Search.message = if (Search.results.isEmpty()) "Nothing found" else ""
            } catch (e: CancellationException) {
                Search.message = ""
                throw e
            } catch (e: Exception) {
                Search.message = "Couldn't search. Check your connection and try again."
            } finally {
                Search.busy = false
            }
        }
    }

    OutlinedTextField(
        value = text,
        onValueChange = { text = it },
        modifier = Modifier.fillMaxWidth(),
        placeholder = { Text("Paste a link or search") },
        keyboardOptions = KeyboardOptions(imeAction = ImeAction.Search),
        keyboardActions = KeyboardActions(onSearch = { search() }),
        singleLine = true,
        shape = RoundedCornerShape(14.dp),
        trailingIcon = {
            IconButton(onClick = {
                val clip = context.getSystemService(ClipboardManager::class.java).primaryClip
                val pasted = clip?.takeIf { it.itemCount > 0 }?.getItemAt(0)?.coerceToText(context)?.toString()
                if (pasted != null) text = pasted
            }) { Icon(painterResource(R.drawable.ic_paste), "Paste", tint = MaterialTheme.colorScheme.secondary) }
        },
    )
    if (url == null) {
        if (text.isNotBlank()) {
            OutlinedButton(
                onClick = { search() },
                modifier = Modifier.fillMaxWidth().height(48.dp),
                shape = RoundedCornerShape(14.dp),
            ) { Text("Search videos") }
        }
        if (Search.message.isNotEmpty()) Muted(Search.message)
        Search.results.forEach { found -> FoundRow(found) { text = found.url } }
        if (Search.results.isNotEmpty()) return
    } else if (Search.results.isNotEmpty()) {
        TextButton(onClick = { text = "" }) { Text("‹ Back to results", color = MaterialTheme.colorScheme.secondary) }
    }
    val choice = picker(url)

    fun add(startAt: Long) {
        if (url == null) {
            Toast.makeText(context, "Paste a link first", Toast.LENGTH_SHORT).show()
            return
        }
        Downloads.add(url, choice.title ?: url, choice.music, choice.quality, startAt)
        text = ""
        onAdded()
    }

    Button(onClick = { add(0) }, Modifier.fillMaxWidth().height(50.dp), shape = RoundedCornerShape(14.dp)) {
        Text("Download")
    }
    OutlinedButton(
        onClick = { if (url == null) add(0) else pickTime(context) { add(it) } },
        modifier = Modifier.fillMaxWidth().height(48.dp),
        shape = RoundedCornerShape(14.dp),
    ) { Text("Download later") }
    Muted("Only download videos you own or have permission for.", Modifier.fillMaxWidth())
}

/** The last search, kept while the user moves between tabs. */
private object Search {
    var results by mutableStateOf<List<Found>>(emptyList())
    var message by mutableStateOf("")
    var busy by mutableStateOf(false)
}

@Composable
private fun FoundRow(found: Found, onPick: () -> Unit) {
    val picture by produceState<ImageBitmap?>(null, found.picture) {
        value = withContext(Dispatchers.IO) {
            try {
                URL(found.picture).openStream().use { BitmapFactory.decodeStream(it)?.asImageBitmap() }
            } catch (e: Exception) {
                null
            }
        }
    }
    Card(Modifier.clickable(onClick = onPick)) {
        Row(verticalAlignment = Alignment.CenterVertically) {
            Box(
                Modifier.size(112.dp, 63.dp).clip(RoundedCornerShape(8.dp))
                    .background(MaterialTheme.colorScheme.surfaceVariant),
            ) {
                picture?.let { Image(it, null, Modifier.fillMaxSize(), contentScale = ContentScale.Crop) }
            }
            Spacer(Modifier.width(12.dp))
            Column(Modifier.weight(1f)) {
                Text(found.title, maxLines = 2, overflow = TextOverflow.Ellipsis, fontSize = 14.sp)
                Row(verticalAlignment = Alignment.CenterVertically) {
                    Muted(found.channel, Modifier.weight(1f, fill = false))
                    if (found.verified) {
                        Spacer(Modifier.width(4.dp))
                        Icon(
                            painterResource(R.drawable.ic_check), "Verified channel",
                            Modifier.size(14.dp), tint = MaterialTheme.colorScheme.secondary,
                        )
                    }
                }
                val length = if (found.seconds > 0) "%d:%02d".format(found.seconds / 60, found.seconds % 60) else ""
                Muted(listOf(views(found.views), age(found.published), length).filter { it.isNotEmpty() }.joinToString(" · "))
            }
        }
    }
}

private fun views(n: Long): String {
    if (n < 0) return ""
    val (size, mark) = when {
        n >= 1_000_000_000 -> 1e9 to "B"
        n >= 1_000_000 -> 1e6 to "M"
        n >= 1_000 -> 1e3 to "K"
        else -> return if (n == 1L) "1 view" else "$n views"
    }
    return "%.1f".format(n / size).removeSuffix(".0") + "$mark views"
}

/** How long ago; the site only says roughly. */
private fun age(published: Long): String {
    if (published <= 0) return ""
    val seconds = System.currentTimeMillis() / 1000 - published
    val units = listOf(31_536_000L to "year", 2_592_000L to "month", 604_800L to "week", 86_400L to "day", 3_600L to "hour")
    val (size, name) = units.firstOrNull { seconds >= it.first } ?: return "just now"
    val n = seconds / size
    return "$n $name${if (n == 1L) "" else "s"} ago"
}

private fun pickTime(context: Context, onPick: (Long) -> Unit) {
    val now = Calendar.getInstance()
    TimePickerDialog(context, { _, hour, minute ->
        val at = Calendar.getInstance().apply {
            set(Calendar.HOUR_OF_DAY, hour)
            set(Calendar.MINUTE, minute)
            set(Calendar.SECOND, 0)
        }
        // a time that has passed today means tomorrow
        if (at.timeInMillis <= System.currentTimeMillis()) at.add(Calendar.DATE, 1)
        onPick(at.timeInMillis)
    }, now.get(Calendar.HOUR_OF_DAY), now.get(Calendar.MINUTE), DateFormat.is24HourFormat(context)).show()
}

@Composable
private fun QueueTab() {
    val context = LocalContext.current
    val jobs by Store.jobs.collectAsState()
    val settings by Store.settings.collectAsState()

    Line("${jobs.count { it.state == State.RUNNING }} active · speed limit") {
        val current = SPEEDS.firstOrNull { it.second == settings.limit } ?: SPEEDS[0]
        Choice(current, SPEEDS, { it.first }) { Downloads.setLimit(it.second) }
    }
    if (jobs.isEmpty()) Muted("Nothing here yet. Paste a link on the Download tab, or share one to Clipcub.")
    jobs.forEach { job ->
        Card {
            Row(verticalAlignment = Alignment.CenterVertically) {
                Text(job.title, Modifier.weight(1f), maxLines = 2, overflow = TextOverflow.Ellipsis)
                when (job.state) {
                    State.RUNNING, State.WAITING, State.SCHEDULED ->
                        Action(R.drawable.ic_pause, "Pause") { Downloads.pause(job.id) }
                    State.PAUSED, State.FAILED ->
                        Action(R.drawable.ic_play, "Resume") { Downloads.resume(job.id) }
                    State.DONE -> Action(R.drawable.ic_check, "Open") { open(context, job) }
                }
                Action(R.drawable.ic_close, "Remove from the list") { Downloads.remove(job.id) }
            }
            if (job.state == State.RUNNING || job.state == State.PAUSED) {
                LinearProgressIndicator(
                    progress = { job.percent / 100f },
                    modifier = Modifier.fillMaxWidth(),
                    color = MaterialTheme.colorScheme.secondary,
                )
            }
            Muted(
                when (job.state) {
                    State.RUNNING -> job.note
                    State.WAITING -> job.note.ifEmpty { "Waiting" }
                    State.SCHEDULED -> "Starts at " + DateFormat.getTimeFormat(context).format(Date(job.startAt))
                    State.PAUSED -> "Paused at ${job.percent.toInt()}%"
                    State.DONE -> "Saved to Downloads/Clipcub"
                    State.FAILED -> job.note
                }
            )
        }
    }
}

@Composable
private fun Action(icon: Int, label: String, onClick: () -> Unit) {
    IconButton(onClick = onClick) { Icon(painterResource(icon), label) }
}

@Composable
private fun HistoryTab() {
    val context = LocalContext.current
    val jobs by Store.jobs.collectAsState()
    val done = jobs.filter { it.state == State.DONE }
    if (done.isEmpty()) Muted("Finished downloads show up here.")
    done.forEach { job ->
        Card(Modifier.clickable { open(context, job) }) {
            Text(job.title, maxLines = 2, overflow = TextOverflow.Ellipsis)
            Muted(if (job.music) "Music · ${job.quality}" else "Video · ${job.quality}")
        }
    }
    if (done.isNotEmpty()) {
        TextButton(onClick = { done.forEach { Downloads.remove(it.id) } }) { Text("Clear history (files stay)") }
    }
}

private fun open(context: Context, job: Job) {
    val uri = Uri.parse(job.saved)
    val intent = Intent(Intent.ACTION_VIEW)
        .setDataAndType(uri, context.contentResolver.getType(uri))
        .addFlags(Intent.FLAG_GRANT_READ_URI_PERMISSION)
    try {
        context.startActivity(intent)
    } catch (e: ActivityNotFoundException) {
        Toast.makeText(context, "No app on this phone can open it", Toast.LENGTH_SHORT).show()
    }
}

@Composable
private fun SettingsTab() {
    val context = LocalContext.current
    val s by Store.settings.collectAsState()
    val scope = rememberCoroutineScope()
    var engine by remember { mutableStateOf("") }

    Card { Line("Save to") { Muted("Downloads/Clipcub") } }
    Card {
        Line("Wi-Fi only") {
            Switch(s.wifiOnly, { Store.change(s.copy(wifiOnly = it)); Downloads.pump() })
        }
        Line("Notify when finished") { Switch(s.notify, { Store.change(s.copy(notify = it)) }) }
        Line("Connections per download") {
            Choice(s.connections, listOf(1, 4, 8, 16), { it.toString() }) { Store.change(s.copy(connections = it)) }
        }
    }
    Card {
        Line("Appearance") {
            Choice(s.appearance, listOf("Dark", "Light", "System"), { it }) { Store.change(s.copy(appearance = it)) }
        }
        Line("Save subtitles") { Switch(s.subtitles, { Store.change(s.copy(subtitles = it)) }) }
    }
    Card {
        Line("Update download engine") {
            TextButton(onClick = {
                engine = "Checking…"
                scope.launch {
                    engine = withContext(Dispatchers.IO) { Engine.update(context.applicationContext) }
                        ?: "Couldn't check. Try again later."
                }
            }) { Text("Check", color = MaterialTheme.colorScheme.secondary) }
        }
        if (engine.isNotEmpty()) Muted(engine)
    }
    Muted("Clipcub for Android ${context.packageManager.getPackageInfo(context.packageName, 0).versionName}")
}

@OptIn(ExperimentalMaterial3Api::class)
@Composable
fun ShareSheet(url: String, onClose: () -> Unit, onAdded: () -> Unit) {
    ModalBottomSheet(
        onDismissRequest = onClose,
        sheetState = rememberModalBottomSheetState(skipPartiallyExpanded = true),
    ) {
        Column(
            Modifier.verticalScroll(rememberScrollState()).navigationBarsPadding().padding(16.dp),
            verticalArrangement = Arrangement.spacedBy(12.dp),
        ) {
            Text("Save with Clipcub", fontSize = 18.sp, fontWeight = FontWeight.Medium)
            val choice = picker(url)
            Button(
                onClick = {
                    Downloads.add(url, choice.title ?: url, choice.music, choice.quality)
                    onAdded()
                },
                modifier = Modifier.fillMaxWidth().height(50.dp),
                shape = RoundedCornerShape(14.dp),
            ) { Text("Download") }
        }
    }
}
