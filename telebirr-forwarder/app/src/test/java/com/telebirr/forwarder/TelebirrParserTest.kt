package com.telebirr.forwarder

import com.telebirr.forwarder.data.engine.CustomRegexRules
import com.telebirr.forwarder.data.engine.DynamicRegexEngine
import com.telebirr.forwarder.data.engine.SmsInput
import com.telebirr.forwarder.data.model.TransactionType
import com.telebirr.forwarder.data.parser.TelebirrParser
import org.junit.Assert.*
import org.junit.Test

class TelebirrParserTest {

    @Test
    fun testParseEnglishReceived() {
        val sms = "Dear Customer, you have received ETB 250.00 from 0911223344 (ABEBE KEBEDE) on 28/11/2026 15:30:12. Your current balance is ETB 1,420.50. Transaction number is CC49O55U1N."
        val result = TelebirrParser.parse(sms)

        assertTrue(result.isParsed)
        assertEquals("CC49O55U1N", result.transactionId)
        assertEquals(250.0, result.amount!!, 0.001)
        assertEquals(1420.5, result.balance!!, 0.001)
        assertEquals("0911223344", result.senderPhone)
        assertEquals("ABEBE KEBEDE", result.payerOrSender)
        assertEquals("28/11/2026 15:30:12", result.transactionDate)
        assertEquals(TransactionType.RECEIVED, result.transactionType)
    }

    @Test
    fun testParseEnglishTransferred() {
        val sms = "You have transferred ETB 500.00 to 0922334455 (ALMAZ WORKU) on 28/11/2026 16:10:00. Your current balance is ETB 920.50. Transaction number is AB12CD34EF."
        val result = TelebirrParser.parse(sms)

        assertTrue(result.isParsed)
        assertEquals("AB12CD34EF", result.transactionId)
        assertEquals(500.0, result.amount!!, 0.001)
        assertEquals(920.5, result.balance!!, 0.001)
        assertEquals("0922334455", result.recipientPhone)
        assertEquals("ALMAZ WORKU", result.recipient)
        assertEquals(TransactionType.SENT, result.transactionType)
    }

    @Test
    fun testParseEnglishMerchantPayment() {
        val sms = "You have paid ETB 1,200.00 to Tomoca Coffee (0911556677) on 28/11/2026 14:00:22. Your current balance is ETB 2,120.50. Transaction number is DD33FF44GG."
        val result = TelebirrParser.parse(sms)

        assertTrue(result.isParsed)
        assertEquals("DD33FF44GG", result.transactionId)
        assertEquals(1200.0, result.amount!!, 0.001)
        assertEquals(TransactionType.PAYMENT, result.transactionType)
    }

    @Test
    fun testParseAmharicReceived() {
        val sms = "ውድ ደንበኛ፣ ከ 0911223344 (ABEBE KEBEDE) ETB 350.00 በ 28/11/2026 12:45:10 ደርሶዎታል። ቀሪ ሒሳብዎ ETB 1,770.50 ነው። የግብይት ቁጥር CC99KK88LL ነው።"
        val result = TelebirrParser.parse(sms)

        assertTrue(result.isParsed)
        assertEquals("CC99KK88LL", result.transactionId)
        assertEquals(350.0, result.amount!!, 0.001)
        assertEquals(1770.5, result.balance!!, 0.001)
        assertEquals(TransactionType.RECEIVED, result.transactionType)
    }

    @Test
    fun testParseRealTelebirrMaskedPhoneFormat() {
        val sms = "Dear Firstname \nYou have received ETB 125.50 from Abebe Kebede(2519****9999)  on 28/11/2026 14:22:05. Your transaction number is BKA1234567. Your current E-Money Account balance is ETB 1540.75.\nThank you for using telebirr\nEthio telecom"
        val result = TelebirrParser.parse(sms)

        assertTrue(result.isParsed)
        assertEquals("BKA1234567", result.transactionId)
        assertEquals(125.50, result.amount!!, 0.001)
        assertEquals(1540.75, result.balance!!, 0.001)
        assertEquals("2519****9999", result.senderPhone)
        assertEquals("Abebe Kebede", result.payerOrSender)
        assertEquals("28/11/2026 14:22:05", result.transactionDate)
        assertEquals(TransactionType.RECEIVED, result.transactionType)

        // Verify DynamicRegexEngine handles the exact same format
        val dynamicEngine = DynamicRegexEngine(CustomRegexRules())
        val dynResult = dynamicEngine.parse(SmsInput(sender = "telebirr", body = sms)).transaction
        assertTrue(dynResult.isParsed)
        assertEquals("BKA1234567", dynResult.transactionId)
        assertEquals(125.50, dynResult.amount!!, 0.001)
        assertEquals(1540.75, dynResult.balance!!, 0.001)
        assertEquals("2519****9999", dynResult.senderPhone)
        assertEquals("Abebe Kebede", dynResult.payerOrSender)
    }
}
