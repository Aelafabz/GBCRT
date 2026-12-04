package com.telebirr.forwarder.data.model

import com.google.gson.annotations.SerializedName

data class ComplaintItem(
    @SerializedName("complaint_id")
    val complaintId: String,

    @SerializedName("user_id")
    val userId: Long,

    @SerializedName("purgatory_id")
    val purgatoryId: String? = null,

    @SerializedName("hell_id")
    val hellId: String? = null,

    @SerializedName("item_id")
    val itemId: String? = null,

    @SerializedName("item_title")
    val itemTitle: String? = null,

    @SerializedName("username")
    val username: String? = null,

    @SerializedName("telebirr_phone")
    val telebirrPhone: String,

    @SerializedName("telebirr_name")
    val telebirrName: String? = null,

    @SerializedName("claimed_tx_id")
    val claimedTxId: String? = null,

    @SerializedName("claimed_amount")
    val claimedAmount: Double? = null,

    @SerializedName("bid_amount")
    val bidAmount: Double? = null,

    @SerializedName("notes")
    val notes: String,

    @SerializedName("status")
    val status: String,

    @SerializedName("resolution_notes")
    val resolutionNotes: String? = null,

    @SerializedName("resolved_by")
    val resolvedBy: String? = null,

    @SerializedName("created_at")
    val createdAt: String? = null,

    @SerializedName("resolved_at")
    val resolvedAt: String? = null
)

data class ComplaintsResponse(
    @SerializedName("complaints")
    val complaints: List<ComplaintItem> = emptyList(),

    @SerializedName("open_count")
    val openCount: Int = 0
)

data class ResolveComplaintRequest(
    @SerializedName("action")
    val action: String, // "approve" or "reject"

    @SerializedName("transaction_id")
    val transactionId: String? = null,

    @SerializedName("resolution_notes")
    val resolutionNotes: String? = null
)

data class ResolveComplaintResponse(
    @SerializedName("status")
    val status: String,

    @SerializedName("complaint_id")
    val complaintId: String,

    @SerializedName("new_status")
    val newStatus: String,

    @SerializedName("message")
    val message: String
)
