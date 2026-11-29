package com.telebirr.forwarder.data.model

import com.google.gson.annotations.SerializedName

data class ParsedTransaction(
    @SerializedName("transaction_id")
    val transactionId: String? = null,

    @SerializedName("amount")
    val amount: Double? = null,

    @SerializedName("currency")
    val currency: String = "ETB",

    @SerializedName("payer_or_sender")
    val payerOrSender: String? = null,

    @SerializedName("sender_phone")
    val senderPhone: String? = null,

    @SerializedName("recipient")
    val recipient: String? = null,

    @SerializedName("recipient_phone")
    val recipientPhone: String? = null,

    @SerializedName("balance")
    val balance: Double? = null,

    @SerializedName("transaction_date")
    val transactionDate: String? = null,

    @SerializedName("transaction_type")
    val transactionType: TransactionType = TransactionType.UNKNOWN,

    @SerializedName("is_parsed")
    val isParsed: Boolean = false
)
