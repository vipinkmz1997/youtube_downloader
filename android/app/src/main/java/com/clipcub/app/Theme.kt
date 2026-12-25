package com.clipcub.app

import android.app.Activity
import androidx.compose.foundation.isSystemInDarkTheme
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.darkColorScheme
import androidx.compose.material3.lightColorScheme
import androidx.compose.runtime.Composable
import androidx.compose.runtime.SideEffect
import androidx.compose.runtime.collectAsState
import androidx.compose.runtime.getValue
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.platform.LocalView
import androidx.core.view.WindowCompat

// the same colours as the desktop app
private val Dark = darkColorScheme(
    primary = Color(0xFFA78BFA), onPrimary = Color(0xFF1A0F3D),
    secondary = Color(0xFF22D3EE), onSecondary = Color(0xFF03222A),
    secondaryContainer = Color(0xFF173A4C), onSecondaryContainer = Color(0xFF7EEBFA),
    background = Color(0xFF070A14), onBackground = Color(0xFFEEF2FF),
    surface = Color(0xFF0E1426), onSurface = Color(0xFFEEF2FF),
    surfaceVariant = Color(0xFF131A30), onSurfaceVariant = Color(0xFF8A93B5),
    outline = Color(0xFF2A3560), outlineVariant = Color(0xFF19213B),
    surfaceContainerLow = Color(0xFF111830), surfaceContainer = Color(0xFF0E1426),
    surfaceContainerHigh = Color(0xFF111830), surfaceContainerHighest = Color(0xFF1C2442),
    error = Color(0xFFFB7185),
)

private val Light = lightColorScheme(
    primary = Color(0xFF7C3AED), onPrimary = Color(0xFFFFFFFF),
    secondary = Color(0xFF0891B2), onSecondary = Color(0xFFFFFFFF),
    secondaryContainer = Color(0xFFD5F5FB), onSecondaryContainer = Color(0xFF0E6A80),
    background = Color(0xFFF3F4FB), onBackground = Color(0xFF12153A),
    surface = Color(0xFFFFFFFF), onSurface = Color(0xFF12153A),
    surfaceVariant = Color(0xFFF1F2FA), onSurfaceVariant = Color(0xFF585E86),
    outline = Color(0xFFCDD1E6), outlineVariant = Color(0xFFE4E6F3),
    surfaceContainerLow = Color(0xFFFFFFFF), surfaceContainer = Color(0xFFFFFFFF),
    surfaceContainerHigh = Color(0xFFFFFFFF), surfaceContainerHighest = Color(0xFFE3E5F3),
    error = Color(0xFFD61F45),
)

@Composable
fun ClipcubTheme(content: @Composable () -> Unit) {
    val settings by Store.settings.collectAsState()
    val dark = when (settings.appearance) {
        "Light" -> false
        "Dark" -> true
        else -> isSystemInDarkTheme()
    }
    val view = LocalView.current
    SideEffect {
        val window = (view.context as Activity).window
        WindowCompat.getInsetsController(window, view).apply {
            isAppearanceLightStatusBars = !dark
            isAppearanceLightNavigationBars = !dark
        }
    }
    MaterialTheme(colorScheme = if (dark) Dark else Light, content = content)
}
