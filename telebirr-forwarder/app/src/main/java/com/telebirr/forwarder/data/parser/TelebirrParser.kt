package com.telebirr.forwarder.data.parser

import com.telebirr.forwarder.data.model.ParsedTransaction
import com.telebirr.forwarder.data.model.TransactionType
import java.util.regex.Pattern

object TelebirrParser {

    private const val NUM_REGEX = """(?:[0-9]{1,3}(?:,[0-9]{3})+|[0-9]+)(?:\.[0-9]{1,2})?"""

    // Regex for Transaction ID: handles English ("Transaction number is XYZ" / "Transaction ID:") and Amharic ("የግብይት ቁጥር XYZ")
    private val TXN_ID_PATTERNS = listOf(
        Pattern.compile("""(?i)(?:transaction\s*(?:number|id|no\.?)|የግብይት\s*ቁጥር)\s*(?:is|፡|:)?\s*([a-zA-Z0-9]{6,20})"""),
        Pattern.compile("""\b([A-Z0-9]{10,14})\b""")
    )

    // Regex for Amount: prioritizes action-context "received ETB 50.00" or "paid 50.00 ETB" over trailing balance
    private val AMOUNT_PATTERNS = listOf(
        Pattern.compile("""(?i)(?:received|transferred|sent|paid|deposited|withdrawn|of|ከ|ወደ|ለ)\s+ETB\s*($NUM_REGEX)"""),
        Pattern.compile("""(?i)(?:received|transferred|sent|paid|deposited|withdrawn|of|ከ|ወደ|ለ)\s*($NUM_REGEX)\s*ETB"""),
        Pattern.compile("""(?i)ETB\s*($NUM_REGEX)"""),
        Pattern.compile("""($NUM_REGEX)\s*ETB""")
    )

    // Regex for Account Balance: "current E-Money Account balance is ETB 1,420.50" or "ቀሪ ሒሳብዎ ETB 1,420.50"
    private val BALANCE_PATTERNS = listOf(
        Pattern.compile("""(?i)(?:balance\s*(?:is)?|ቀሪ\s*ሒሳብዎ(?:፡|:)?)\s*(?:is)?\s*(?:ETB)?\s*($NUM_REGEX)"""),
        Pattern.compile("""(?i)ETB\s*($NUM_REGEX)\s*(?:ነው)""")
    )

    // Regex for Counterparty:
    // - "from Firstname Lastname(2519****9999)" (real Telebirr format with masked phone)
    // - "from 0911223344 (ABEBE KEBEDE)" (legacy format)
    private val COUNTERPARTY_PHONE_FIRST = Pattern.compile(
        """(?i)(?:from|to|ከ|ወደ|ለ)\s+([0-9+*]{7,15})\s*(?:\(([^)]+)\))?"""
    )
    private val COUNTERPARTY_NAME_FIRST = Pattern.compile(
        """(?i)(?:from|to|ከ|ወደ|ለ)\s+([A-Za-z\u1200-\u137F0-9._'-]+(?:\s+[A-Za-z\u1200-\u137F0-9._'-]+)*)\s*\(([0-9+*]{7,15})\)"""
    )

    // Regex for Date & Time (e.g. "28/11/2026 14:22:10" or "2026-11-28 14:22:10")
    private val DATE_TIME_PATTERN = Pattern.compile(
        """(?i)(?:on|በ)\s*([0-9]{2,4}[/-][0-9]{2}[/-][0-9]{2,4}\s+[0-9]{2}:[0-9]{2}(?::[0-9]{2})?)"""
    )

    fun parse(rawBody: String): ParsedTransaction {
        val trimmed = rawBody.trim()
        val type = detectTransactionType(trimmed)
        val txnId = extractTransactionId(trimmed)
        val amount = extractAmount(trimmed)
        val balance = extractBalance(trimmed)
        val dateTime = extractDateTime(trimmed)
        val (counterpartyPhone, counterpartyName) = extractCounterparty(trimmed)

        val isReceived = (type == TransactionType.RECEIVED)
        val senderPhone = if (isReceived) counterpartyPhone else null
        val senderName = if (isReceived) counterpartyName else null
        val recipientPhone = if (!isReceived && counterpartyPhone != null) counterpartyPhone else null
        val recipientName = if (!isReceived && counterpartyName != null) counterpartyName else null

        val hasMeaningfulData = txnId != null || amount != null || balance != null

        return ParsedTransaction(
            transactionId = txnId,
            amount = amount,
            currency = "ETB",
            payerOrSender = senderName,
            senderPhone = senderPhone,
            recipient = recipientName,
            recipientPhone = recipientPhone,
            balance = balance,
            transactionDate = dateTime,
            transactionType = type,
            isParsed = hasMeaningfulData
        )
    }

    private fun detectTransactionType(text: String): TransactionType {
        val lower = text.lowercase()
        return when {
            lower.contains("received") || lower.contains("ደርሶዎታል") || lower.contains("ገቢ ተደርጓል") -> TransactionType.RECEIVED
            lower.contains("transferred") || lower.contains("sent") || lower.contains("አስተላልፈዋል") -> TransactionType.SENT
            lower.contains("paid") || lower.contains("ከፍለዋል") || lower.contains("ክፍያ") -> TransactionType.PAYMENT
            lower.contains("deposited") || lower.contains("ገቢ አድርገዋል") -> TransactionType.CASH_IN
            lower.contains("withdrawn") || lower.contains("ወጪ አድርገዋል") -> TransactionType.CASH_OUT
            lower.contains("bought airtime") || lower.contains("አየር ሰዓት") || lower.contains("package") -> TransactionType.AIRTIME
            else -> TransactionType.UNKNOWN
        }
    }

    private fun extractTransactionId(text: String): String? {
        for (pattern in TXN_ID_PATTERNS) {
            val matcher = pattern.matcher(text)
            if (matcher.find()) {
                val candidate = matcher.group(1)?.trim()
                if (!candidate.isNullOrBlank() && candidate.length >= 6) {
                    return candidate
                }
            }
        }
        return null
    }

    private fun extractAmount(text: String): Double? {
        for (pattern in AMOUNT_PATTERNS) {
            val matcher = pattern.matcher(text)
            if (matcher.find()) {
                val rawVal = matcher.group(1)?.replace(",", "")?.trim()
                val parsed = rawVal?.toDoubleOrNull()
                if (parsed != null && parsed > 0) {
                    return parsed
                }
            }
        }
        return null
    }

    private fun extractBalance(text: String): Double? {
        for (pattern in BALANCE_PATTERNS) {
            val matcher = pattern.matcher(text)
            if (matcher.find()) {
                val rawVal = matcher.group(1)?.replace(",", "")?.trim()
                val parsed = rawVal?.toDoubleOrNull()
                if (parsed != null) {
                    return parsed
                }
            }
        }
        return null
    }

    private fun extractDateTime(text: String): String? {
        val matcher = DATE_TIME_PATTERN.matcher(text)
        if (matcher.find()) {
            return matcher.group(1)?.trim()
        }
        return null
    }

    private fun extractCounterparty(text: String): Pair<String?, String?> {
        val phoneFirstMatcher = COUNTERPARTY_PHONE_FIRST.matcher(text)
        if (phoneFirstMatcher.find()) {
            val phone = phoneFirstMatcher.group(1)?.trim()
            val name = phoneFirstMatcher.group(2)?.trim()
            return Pair(phone, name)
        }

        val nameFirstMatcher = COUNTERPARTY_NAME_FIRST.matcher(text)
        if (nameFirstMatcher.find()) {
            val name = nameFirstMatcher.group(1)?.trim()
            val phone = nameFirstMatcher.group(2)?.trim()
            return Pair(phone, name)
        }

        return Pair(null, null)
    }
}
