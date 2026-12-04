package dev.ultron.app

import android.accessibilityservice.AccessibilityService
import android.accessibilityservice.GestureDescription
import android.graphics.Path
import android.view.accessibility.AccessibilityEvent
import android.view.accessibility.AccessibilityNodeInfo
import org.json.JSONObject

/**
 * The bridge between Python and Android's UI.
 *
 * Python calls `UltronAccessibility.clicks["label"]` and this class performs the
 * tap. Everything here is narrow on purpose: look up a node by text, tap it,
 * go back, go home, list what is on screen. No synthetic key injection, no
 * hidden overlay, and every call comes from the user's own request.
 */
class UltronAccessibilityService : AccessibilityService() {

    companion object {
        @Volatile
        private var instance: UltronAccessibilityService? = null

        fun screenSummary(): String {
            val root = instance?.rootInActiveWindow ?: return "{\"error\":\"accessibility not enabled\"}"
            val nodes = mutableListOf<JSONObject>()
            collect(root, nodes, 0)
            return JSONObject().put("package", root.packageName ?: "").put("nodes", nodes).toString()
        }

        fun tapLabel(label: String): Boolean {
            val root = instance?.rootInActiveWindow ?: return false
            val target = findByText(root, label) ?: return false
            var node: AccessibilityNodeInfo? = target
            while (node != null) {
                if (node.isClickable) {
                    return node.performAction(AccessibilityNodeInfo.ACTION_CLICK)
                }
                node = node.parent
            }
            return instance?.tapCenter(target.boundsInScreen.centerX(), target.boundsInScreen.centerY()) ?: false
        }

        fun global(action: String): Boolean {
            val service = instance ?: return false
            return when (action) {
                "back" -> service.performGlobalAction(GLOBAL_ACTION_BACK)
                "home" -> service.performGlobalAction(GLOBAL_ACTION_HOME)
                "recents" -> service.performGlobalAction(GLOBAL_ACTION_RECENTS)
                else -> false
            }
        }

        private fun collect(node: AccessibilityNodeInfo, out: MutableList<JSONObject>, depth: Int) {
            if (depth > 24 || out.size > 120) return
            val text = node.text?.toString() ?: node.contentDescription?.toString()
            if (!text.isNullOrBlank()) {
                out.add(
                    JSONObject()
                        .put("text", text.take(120))
                        .put("class", node.className?.toString() ?: "")
                        .put("clickable", node.isClickable)
                )
            }
            for (index in 0 until node.childCount) {
                node.getChild(index)?.let { collect(it, out, depth + 1) }
            }
        }

        private fun findByText(node: AccessibilityNodeInfo, needle: String): AccessibilityNodeInfo? {
            val text = node.text?.toString() ?: node.contentDescription?.toString()
            if (text != null && text.contains(needle, ignoreCase = true)) return node
            for (index in 0 until node.childCount) {
                node.getChild(index)?.let { found ->
                    findByText(found, needle)?.let { return it }
                }
            }
            return null
        }
    }

    override fun onServiceConnected() {
        instance = this
    }

    override fun onDestroy() {
        instance = null
        super.onDestroy()
    }

    override fun onAccessibilityEvent(event: AccessibilityEvent?) { /* pull-based by design */ }

    override fun onInterrupt() { /* nothing to interrupt */ }

    private fun tapCenter(x: Int, y: Int): Boolean {
        val path = Path().apply { moveTo(x.toFloat(), y.toFloat()) }
        val gesture = GestureDescription.Builder()
            .addStroke(GestureDescription.StrokeDescription(path, 0, 60))
            .build()
        return dispatchGesture(gesture, null, null)
    }
}
