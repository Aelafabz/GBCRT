package com.telebirr.forwarder.data.engine

data class EngineDescriptor(
    val id: String,
    val name: String,
    val description: String
)

object EngineRegistry {

    const val ENGINE_TELEBIRR_STANDARD = "telebirr_standard"
    const val ENGINE_DYNAMIC_REGEX = "dynamic_regex"

    fun getEngine(engineId: String, customRules: CustomRegexRules): SmsFilterParserEngine {
        return when (engineId) {
            ENGINE_DYNAMIC_REGEX -> DynamicRegexEngine(customRules)
            else -> TelebirrStandardEngine()
        }
    }

    fun listAvailableEngines(): List<EngineDescriptor> {
        return listOf(
            EngineDescriptor(
                id = ENGINE_TELEBIRR_STANDARD,
                name = "Telebirr Standard (Built-in)",
                description = "Default optimized engine supporting English & Amharic Telebirr formats."
            ),
            EngineDescriptor(
                id = ENGINE_DYNAMIC_REGEX,
                name = "Configurable Dynamic Regex Engine",
                description = "Atomic module with customizable regex rules for format changes or alternative providers."
            )
        )
    }
}
