package com.telebirr.forwarder.data.model

enum class TransactionType {
    RECEIVED,        // Received money from person or business
    SENT,            // Sent / transferred money to person
    PAYMENT,         // Paid merchant / bill
    CASH_IN,         // Deposited at agent / bank
    CASH_OUT,        // Withdrawn at agent / ATM
    AIRTIME,         // Airtime or package purchase
    UNKNOWN          // Other / general notification from telebirr
}
