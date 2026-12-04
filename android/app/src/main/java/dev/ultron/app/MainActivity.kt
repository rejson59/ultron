package dev.ultron.app

import android.Manifest
import android.content.Intent
import android.content.pm.PackageManager
import android.net.Uri
import android.os.Build
import android.os.Bundle
import android.provider.Settings
import android.widget.Button
import android.widget.LinearLayout
import android.widget.ScrollView
import android.widget.TextView
import android.webkit.WebView
import android.webkit.WebViewClient
import androidx.activity.result.contract.ActivityResultContracts
import androidx.appcompat.app.AppCompatActivity
import androidx.core.content.ContextCompat
import com.chaquo.python.Python
import com.chaquo.python.android.AndroidPlatform

/**
 * The phone app.
 *
 * Two jobs, and the app does both without a computer present:
 *
 * 1. **Run the agent locally.** Python starts in-process (Chaquopy), the
 *    companion server binds to 127.0.0.1, and the WebView points at it. The
 *    same PWA the desktop serves, but hosted by the phone itself.
 * 2. **Ask for permissions once.** Android's own dialogs plus the app's
 *    capability screen — file access, notifications, microphone, camera,
 *    overlay, accessibility — collected during setup so the user is never
 *    interrupted mid-task. Accessibility is special: Android will only enable
 *    it from Settings, so we explain why and open that screen directly.
 */
class MainActivity : AppCompatActivity() {

    private lateinit var web: WebView
    private lateinit var setupPanel: LinearLayout
    private lateinit var status: TextView

    private val requestMedia = registerForActivityResult(ActivityResultContracts.RequestMultiplePermissions()) { grants ->
        if (grants.values.all { it }) {
            status.text = getString(R.string.setup_media_ok)
        } else {
            status.text = getString(R.string.setup_media_denied)
        }
    }

    override fun onCreate(savedInstanceState: Bundle?) {
        super.onCreate(savedInstanceState)

        setupPanel = LinearLayout(this).apply {
            orientation = LinearLayout.VERTICAL
            setPadding(48, 96, 48, 48)
        }
        status = TextView(this).apply {
            text = getString(R.string.setup_intro)
            textSize = 16f
            setPadding(0, 0, 0, 32)
        }
        setupPanel.addView(status)

        addAction(R.string.setup_files) { requestStorage() }
        addAction(R.string.setup_notifications) { requestNotifications() }
        addAction(R.string.setup_media) {
            requestMedia.launch(
                arrayOf(
                    Manifest.permission.RECORD_AUDIO,
                    Manifest.permission.CAMERA,
                )
            )
        }
        addAction(R.string.setup_overlay) { openOverlaySettings() }
        addAction(R.string.setup_accessibility) { openAccessibilitySettings() }
        addAction(R.string.setup_start) { startAgent() }

        web = WebView(this).apply {
            settings.javaScriptEnabled = true
            settings.domStorageEnabled = true
            webViewClient = WebViewClient()
        }

        val root = ScrollView(this).apply { addView(setupPanel) }
        setContentView(root)
    }

    private fun addAction(labelRes: Int, onClick: () -> Unit) {
        setupPanel.addView(
            Button(this).apply {
                setText(labelRes)
                setOnClickListener { onClick() }
            },
            LinearLayout.LayoutParams(
                LinearLayout.LayoutParams.MATCH_PARENT,
                LinearLayout.LayoutParams.WRAP_CONTENT
            ).apply { bottomMargin = 16 }
        )
    }

    // ── Android's own permission prompts, asked together ─────────────────
    private fun requestStorage() {
        if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.R) {
            // Android 11+: all-files access can only be granted from Settings.
            startActivity(Intent(Settings.ACTION_MANAGE_APP_ALL_FILES_ACCESS_PERMISSION,
                Uri.parse("package:$packageName")))
        } else {
            requestMedia.launch(
                arrayOf(
                    Manifest.permission.READ_EXTERNAL_STORAGE,
                    Manifest.permission.WRITE_EXTERNAL_STORAGE,
                )
            )
        }
    }

    private fun requestNotifications() {
        if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.TIRAMISU) {
            requestMedia.launch(arrayOf(Manifest.permission.POST_NOTIFICATIONS))
        } else {
            status.text = getString(R.string.setup_notifications_none)
        }
    }

    private fun openOverlaySettings() {
        startActivity(Intent(Settings.ACTION_MANAGE_OVERLAY_PERMISSION, Uri.parse("package:$packageName")))
    }

    private fun openAccessibilitySettings() {
        // Android will not grant this programmatically, by design. We open the
        // exact screen and let the user flip the switch.
        startActivity(Intent(Settings.ACTION_ACCESSIBILITY_SETTINGS))
    }

    // ── the agent itself ─────────────────────────────────────────────────
    private fun startAgent() {
        status.text = getString(R.string.setup_starting)
        Thread {
            try {
                if (!Python.isStarted()) {
                    Python.start(AndroidPlatform(this))
                }
                val py = Python.getInstance()
                val service = py.getModule("ultron.android_host")
                val port = service.callAttr("start", filesDir.absolutePath).toInt()
                runOnUiThread {
                    setupPanel.visibility = LinearLayout.GONE
                    setContentView(web)
                    web.loadUrl("http://127.0.0.1:$port/")
                }
            } catch (exc: Exception) {
                runOnUiThread {
                    status.text = getString(R.string.setup_failed, exc.message ?: exc.javaClass.simpleName)
                }
            }
        }.start()
    }

    private fun has(permission: String): Boolean =
        ContextCompat.checkSelfPermission(this, permission) == PackageManager.PERMISSION_GRANTED
}
