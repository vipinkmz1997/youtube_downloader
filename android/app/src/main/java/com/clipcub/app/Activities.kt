package com.clipcub.app

import android.Manifest
import android.app.Application
import android.content.Intent
import android.os.Build
import android.os.Bundle
import android.widget.Toast
import androidx.activity.ComponentActivity
import androidx.activity.compose.setContent
import androidx.activity.enableEdgeToEdge
import androidx.activity.result.contract.ActivityResultContracts
import kotlinx.coroutines.MainScope
import kotlinx.coroutines.launch

class ClipcubApp : Application() {
    override fun onCreate() {
        super.onCreate()
        Store.load(this)
        DownloadService.channels(this)
        Downloads.start(this)
        MainScope().launch { Engine.start(this@ClipcubApp) }
    }
}

class MainActivity : ComponentActivity() {
    private val askNotifications =
        registerForActivityResult(ActivityResultContracts.RequestPermission()) {}

    override fun onCreate(savedInstanceState: Bundle?) {
        super.onCreate(savedInstanceState)
        enableEdgeToEdge()
        if (Build.VERSION.SDK_INT >= 33) askNotifications.launch(Manifest.permission.POST_NOTIFICATIONS)
        setContent { ClipcubTheme { MainScreen() } }
    }

    override fun onResume() {
        super.onResume()
        if (Downloads.busy) DownloadService.wake(this)
        Downloads.pump()
    }
}

/** What opens when a link is shared to Clipcub from another app. */
class ShareActivity : ComponentActivity() {
    override fun onCreate(savedInstanceState: Bundle?) {
        super.onCreate(savedInstanceState)
        enableEdgeToEdge()
        val text = intent?.takeIf { it.action == Intent.ACTION_SEND }?.getStringExtra(Intent.EXTRA_TEXT)
        val url = findLink(text.orEmpty())
        if (url == null) {
            Toast.makeText(this, "There is no link in what was shared", Toast.LENGTH_LONG).show()
            finish()
            return
        }
        setContent {
            ClipcubTheme {
                ShareSheet(url, onClose = { finish() }, onAdded = {
                    Toast.makeText(this, "Added to the Clipcub queue", Toast.LENGTH_SHORT).show()
                    finish()
                })
            }
        }
    }
}

fun findLink(text: String): String? = Regex("""https?://\S+""").find(text)?.value
