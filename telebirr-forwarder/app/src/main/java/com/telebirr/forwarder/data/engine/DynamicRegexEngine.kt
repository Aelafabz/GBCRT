package com.telebirr.forwarder.data.engine

import com.telebirr.forwarder.data.model.ParsedTransaction
import com.telebirr.forwarder.data.model.TransactionType
import java.util.regex.Pattern

data class CustomRegexRules(
    val txnIdPattern: String = """(?i)(?:transaction\s*(?:number|id|no\.?)|የግብይት\s*ቁጥር)\s*(?:is|፡|:)?\s*([a-zA-Z0-9]{6,20})""",
    val amountPattern: String = """(?i)(?:received|transferred|sent|paid|deposited|withdrawn|of|ከ|ወደ|ለ)\s+ETB\s*((?:[0-9]{1,3}(?:,[0-9]{3})+|[0-9]+)(?:\.[0-9]{1,2})?)|(?:received|transferred|sent|paid|deposited|withdrawn|of|ከ|ወደ|ለ)\s*((?:[0-9]{1,3}(?:,[0-9]{3})+|[0-9]+)(?:\.[0-9]{1,2})?)\s*ETB|ETB\s*((?:[0-9]{1,3}(?:,[0-9]{3})+|[0-9]+)(?:\.[0-9]{1,2})?)""",
    val balancePattern: String = """(?i)(?:balance\s*(?:is)?|ቀሪ\s*ሒሳብዎ(?:፡|:)?)\s*(?:is)?\s*(?:ETB)?\s*((?:[0-9]{1,3}(?:,[0-9]{3})+|[0-9]+)(?:\.[0-9]{1,2})?)""",
    val counterpartyPattern: String = """(?i)(?:from|to|ከ|ወደ|ለ)\s+(?:([A-Za-z\u1200-\u137F0-9._'-]+(?:\s+[A-Za-z\u1200-\u137F0-9._'-]+)*)\s*\(([0-9+*]{7,15})\)|([0-9+*]{7,15})\s*(?:\(([^)]+)\))?)""",
    val datePattern: String = """(?i)(?:on|በ)\s*([0-9]{2,4}[/-][0-9]{2}[/-][0-9]{2,4}\s+[0-9]{2}:[0-9]{2}(?::[0-9]{2})?)""",
    val currency: String = "ETB"
)

class DynamicRegexEngine(private val rules: CustomRegexRules) : SmsFilterParserEngine {
    override val id: String = "dynamic_regex"
    override val displayName: String = "Custom Configurable Regex Engine"
    override val description: String = "User-customizable regex rules for adapting to SMS format updates or alternative providers."
    override val version: String = "1.1.0"

    override fun evaluate(
        input: SmsInput,
        includedSenders: List<String>,
        excludedSenders: List<String>
    ): FilterEvaluation {
        val normalizedSender = input.sender.trim().lowercase()

        // Denylist takes priority
        for (excluded in excludedSenders) {
            val normEx = excluded.trim().lowercase()
            if (normEx.isNotEmpty() && (normalizedSender.contains(normEx) || normEx.contains(normalizedSender))) {
                return FilterEvaluation(false, "Sender matches exclusion rule: '$excluded'")
            }
        }

        // Allowlist check
        if (includedSenders.isNotEmpty()) {
            val isIncluded = includedSenders.any { included ->
                val normIn = included.trim().lowercase()
                normIn.isNotEmpty() && (normalizedSender.contains(normIn) || normIn.contains(normalizedSender))
            }
            if (!isIncluded) {
                return FilterEvaluation(false, "Sender not in included list")
            }
        }

        return FilterEvaluation(true, "Sender passed filter evaluation")
    }

    override fun parse(input: SmsInput): ParseResult {
        val text = input.body.trim()

        val txnId = extractFirstGroup(text, rules.txnIdPattern)
        val amount = extractAmount(text, rules.amountPattern)
        val balance = extractAmount(text, rules.balancePattern)
        val date = extractFirstGroup(text, rules.datePattern)
        val (counterpartyPhone, counterpartyName) = extractCounterparty(text, rules.counterpartyPattern)

        val lower = text.lowercase()
        val type = when {
            lower.contains("received") || lower.contains("ደርሶዎታል") || lower.contains("ገቢ") -> TransactionType.RECEIVED
            lower.contains("transferred") || lower.contains("sent") || lower.contains("አስተላልፈዋል") -> TransactionType.SENT
            lower.contains("paid") || lower.contains("ከፍለዋል") -> TransactionType.PAYMENT
            lower.contains("deposited") -> TransactionType.CASH_IN
            lower.contains("withdrawn") || lower.contains("ወጪ") -> TransactionType.CASH_OUT
            lower.contains("airtime") || lower.contains("አየር") -> TransactionType.AIRTIME
            else -> TransactionType.UNKNOWN
        }

        val isReceived = (type == TransactionType.RECEIVED)
        val senderPhone = if (isReceived) counterpartyPhone else null
        val senderName = if (isReceived) counterpartyName else null
        val recipientPhone = if (!isReceived) counterpartyPhone else null
        val recipientName = if (!isReceived) counterpartyName else null

        val isParsed = txnId != null || amount != null || balance != null

        val transaction = ParsedTransaction(
            transactionId = txnId,
            amount = amount,
            currency = rules.currency,
            payerOrSender = senderName,
            senderPhone = senderPhone,
            recipient = recipientName,
            recipientPhone = recipientPhone,
            balance = balance,
            transactionDate = date,
            transactionType = type,
            isParsed = isParsed
        )

        return ParseResult(
            isMatched = isParsed,
            transaction = transaction,
            engineId = id,
            engineVersion = version
        )
    }

    private fun extractFirstGroup(text: String, patternStr: String): String? {
        return try {
            val pattern = Pattern.compile(patternStr)
            val matcher = pattern.matcher(text)
            if (matcher.find()) {
                val groupCount = matcher.groupCount()
                for (i in 1..groupCount) {
                    val g = matcher.group(i)
                    if (!g.isNullOrBlank()) return g.trim()
                }
            }
            null
        } catch (e: Exception) {
            null
        }
    }

    private fun extractAmount(text: String, patternStr: String): Double? {
        return try {
            val pattern = Pattern.compile(patternStr)
            val matcher = pattern.matcher(text)
            if (matcher.find()) {
                val groupCount = matcher.groupCount()
                for (i in 1..groupCount) {
                    val g = matcher.group(i)
                    if (!g.isNullOrBlank()) {
                        val cleaned = g.replace(",", "").trim()
                        val parsed = cleaned.toDoubleOrNull()
                        if (parsed != null) return parsed
                    }
                }
            }
            null
        } catch (e: Exception) {
            null
        }
    }

    private fun extractCounterparty(text: String, patternStr: String): Pair<String?, String?> {
        return try {
            val pattern = Pattern.compile(patternStr)
            val matcher = pattern.matcher(text)
            if (matcher.find()) {
                val count = matcher.groupCount()
                if (count >= 4) {
                    // Alternating (name, phone) | (phone, name)
                    val g1 = matcher.group(1)?.trim()
                    val g2 = matcher.group(2)?.trim()
                    val g3 = matcher.group(3)?.trim()
                    val g4 = matcher.group(4)?.trim()
                    if (!g2.isNullOrBlank()) {
                        Pair(g2, g1)
                    } else {
                        Pair(g3, g4)
                    }
                } else {
                    val first = matcher.group(1)?.trim()
                    val second = if (count >= 2) matcher.group(2)?.trim() else null
                    // Heuristic: detect which group is phone vs name
                    if (first != null && first.any { it.isDigit() || it == '*' }) {
                        Pair(first, second)
                    } else {
                        Pair(second, first)
                    }
                }
            } else {
                Pair(null, null)
            }
        } catch (e: Exception) {
            Pair(null, null)
        }
    }
}
