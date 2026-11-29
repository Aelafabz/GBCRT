package com.telebirr.forwarder.data.engine

import com.telebirr.forwarder.data.parser.TelebirrParser

class TelebirrStandardEngine : SmsFilterParserEngine {
    override val id: String = "telebirr_standard"
    override val displayName: String = "Telebirr Standard (English & Amharic)"
    override val description: String = "Built-in parser for standard Telebirr receipt, transfer, and payment SMS patterns."
    override val version: String = "1.0.0"

    override fun evaluate(
        input: SmsInput,
        includedSenders: List<String>,
        excludedSenders: List<String>
    ): FilterEvaluation {
        val normalizedSender = input.sender.trim().lowercase()

        // 1. Check excluded list (denylist takes precedence)
        for (excluded in excludedSenders) {
            val normEx = excluded.trim().lowercase()
            if (normEx.isNotEmpty() && (normalizedSender.contains(normEx) || normEx.contains(normalizedSender))) {
                return FilterEvaluation(false, "Sender matches exclusion rule: '$excluded'")
            }
        }

        // 2. Check included list (allowlist)
        if (includedSenders.isNotEmpty()) {
            val isIncluded = includedSenders.any { included ->
                val normIn = included.trim().lowercase()
                normIn.isNotEmpty() && (normalizedSender.contains(normIn) || normIn.contains(normalizedSender))
            }
            if (!isIncluded) {
                return FilterEvaluation(false, "Sender not in included list")
            }
        }

        return FilterEvaluation(true, "Sender accepted by allowlist")
    }

    override fun parse(input: SmsInput): ParseResult {
        val parsed = TelebirrParser.parse(input.body)
        return ParseResult(
            isMatched = parsed.isParsed,
            transaction = parsed,
            engineId = id,
            engineVersion = version
        )
    }
}
