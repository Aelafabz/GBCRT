package com.telebirr.forwarder.data.engine

import com.telebirr.forwarder.data.model.ParsedTransaction

data class SmsInput(
    val sender: String,
    val body: String,
    val timestamp: Long = System.currentTimeMillis()
)

data class FilterEvaluation(
    val shouldProcess: Boolean,
    val matchedReason: String = ""
)

data class ParseResult(
    val isMatched: Boolean,
    val transaction: ParsedTransaction,
    val engineId: String,
    val engineVersion: String
)

/**
 * Atomic Pluggable SMS Filter and Parsing Engine Interface.
 *
 * Any new parser (for other financial providers, banking SMS, or new Telebirr structures)
 * implements this single interface with identical input/output contracts.
 */
interface SmsFilterParserEngine {
    val id: String
    val displayName: String
    val description: String
    val version: String

    /**
     * Evaluates whether the incoming SMS should be accepted based on sender allow/deny lists and content.
     */
    fun evaluate(
        input: SmsInput,
        includedSenders: List<String>,
        excludedSenders: List<String>
    ): FilterEvaluation

    /**
     * Executes regex extraction to produce a structured ParsedTransaction.
     */
    fun parse(input: SmsInput): ParseResult
}
