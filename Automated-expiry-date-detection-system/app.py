# ── IMPORTS ──────────────────────────────────────────────────────────────────
import streamlit as st
import google.generativeai as genai
import base64, json, os, io
import pandas as pd
from datetime import date, datetime
from dotenv import load_dotenv
from PIL import Image

# For barcode scanning
try:
    from pyzbar.pyzbar import decode as decode_barcode
    BARCODE_AVAILABLE = True
except:
    BARCODE_AVAILABLE = False

# ── LOAD ENV & CONFIGURE GEMINI ──────────────────────────────────────────────
load_dotenv()
genai.configure(api_key=os.getenv("GEMINI_API_KEY"))

# ── PAGE CONFIG ───────────────────────────────────────────────────────────────
st.set_page_config(
    page_title="AI Expiry Detector",
    page_icon="ExD",
    layout="wide"
)

# ── CONSTANTS ─────────────────────────────────────────────────────────────────
CSV_FILE = "stock_log.csv"   # all entries saved here automatically

# ── HELPER: CALL GEMINI AI ───────────────────────────────────────────────────
def call_gemini(prompt_text, pil_image=None):
    """
    Sends text (+ optional image) to Gemini and returns the reply string.
    """
    model = genai.GenerativeModel("gemini-2.0-flash")
    try:
        if pil_image:
            response = model.generate_content([prompt_text, pil_image])
        else:
            response = model.generate_content(prompt_text)
        return response.text
    except Exception as e:
        return f"ERROR: {e}"

# ── HELPER: LOAD CSV INTO DATAFRAME ──────────────────────────────────────────
def load_log():
    """Read the CSV file. If it doesn't exist yet, return empty dataframe."""
    if os.path.exists(CSV_FILE):
        return pd.read_csv(CSV_FILE)
    else:
        return pd.DataFrame(columns=[
            "Product", "Category", "Mfg Date", "Expiry Date",
            "Days Left", "Qty", "Supplier", "Barcode",
            "AI Verdict", "AI Note", "Added On"
        ])

# ── HELPER: SAVE ONE ENTRY TO CSV ─────────────────────────────────────────────
def save_to_log(entry: dict):
    """Append one entry dict to the CSV file."""
    df = load_log()
    new_row = pd.DataFrame([entry])
    df = pd.concat([df, new_row], ignore_index=True)
    df.to_csv(CSV_FILE, index=False)

# ── HELPER: STATUS EMOJI ──────────────────────────────────────────────────────
def status_dot(days):
    if days is None: return "🔵"
    if days < 0:     return "🔴"
    if days < 30:    return "🟡"
    return "🟢"

# ── HELPER: SCAN BARCODE FROM IMAGE ──────────────────────────────────────────
def scan_barcode(pil_image):
    """
    Try to read any barcode/QR code from a PIL image.
    Returns the barcode string or None.
    """
    if not BARCODE_AVAILABLE:
        return None
    try:
        barcodes = decode_barcode(pil_image)
        if barcodes:
            return barcodes[0].data.decode("utf-8")
    except:
        pass
    return None

# ── APP TITLE ─────────────────────────────────────────────────────────────────
st.title("AI Expiry Detection & Stock Management")
st.caption("Warehouse edition — Gemini AI · CSV persistence · Barcode scanning")
st.divider()

# ── TABS ──────────────────────────────────────────────────────────────────────
tab1, tab2, tab3, tab4 = st.tabs([
    "Scan & Detect",
    "Manual Entry",
    "Stock Log",
    "Dashboard"
])


# ════════════════════════════════════════════════════════════════════════════════
# TAB 1 — IMAGE SCAN + BARCODE
# ════════════════════════════════════════════════════════════════════════════════
with tab1:
    st.subheader("Scan product image")
    st.write("Upload a photo of the product label. AI will detect expiry date. Barcodes are also scanned automatically.")

    uploaded = st.file_uploader(
        "Upload product image",
        type=["jpg", "jpeg", "png", "webp"],
        help="Clear photo of the label works best"
    )

    if uploaded:
        pil_img = Image.open(uploaded)
        st.image(pil_img, caption="Uploaded product", width=380)

        # ── Auto barcode scan ─────────────────────────────────────────────
        barcode_val = scan_barcode(pil_img)
        if barcode_val:
            st.success(f"Barcode detected: `{barcode_val}`")
        else:
            st.info("No barcode found in image (or pyzbar not installed).")

        col1, col2 = st.columns(2)
        with col1:
            product_name = st.text_input("Product name (optional)", placeholder="e.g. Amul Milk 500ml")
        with col2:
            batch_no = st.text_input("Batch / Lot no.", placeholder="e.g. B2024-0812")

        if st.button("Detect Expiry with AI", type="primary"):
            prompt = f"""You are an AI expiry detection system for a warehouse stock management tool.
Analyze the product image provided.
Product name (if known): {product_name or 'unknown'}
Batch: {batch_no or 'unknown'}

Respond ONLY in JSON — no markdown, no extra text:
{{
  "detected_name": "product name or Unknown",
  "detected_expiry": "MM/YYYY or DD/MM/YYYY if visible, else null",
  "detected_mfg": "MM/YYYY or DD/MM/YYYY if visible, else null",
  "confidence": "High/Medium/Low",
  "status": "Valid/Expiring Soon/Expired/Undetected",
  "days_until_expiry": number_or_null,
  "warnings": ["list of issues or empty list"],
  "recommendation": "one-line action"
}}"""

            with st.spinner("Gemini AI is analyzing..."):
                raw = call_gemini(prompt, pil_img)

                if raw.startswith("ERROR"):
                    st.error(raw)
                else:
                    try:
                        clean = raw.replace("```json","").replace("```","").strip()
                        result = json.loads(clean)

                        st.success("✅ Detection complete!")

                        c1, c2, c3 = st.columns(3)
                        c1.metric("Product",      result.get("detected_name", "—"))
                        c2.metric("Expiry",       result.get("detected_expiry") or "Not detected")
                        c3.metric("Confidence",   result.get("confidence", "—"))

                        c4, c5 = st.columns(2)
                        c4.metric("Status",       result.get("status", "—"))
                        days = result.get("days_until_expiry")
                        c5.metric("Days Until Expiry", f"{days} days" if days is not None else "—")

                        for w in result.get("warnings", []):
                            st.warning(f"⚠️ {w}")

                        st.info(f"{result.get('recommendation','')}")

                        # ── Save to CSV ───────────────────────────────────
                        if st.button("Save this to stock log"):
                            save_to_log({
                                "Product":     result.get("detected_name", product_name or "Unknown"),
                                "Category":    "—",
                                "Mfg Date":    result.get("detected_mfg", "—"),
                                "Expiry Date": result.get("detected_expiry", "—"),
                                "Days Left":   days,
                                "Qty":         "—",
                                "Supplier":    "—",
                                "Barcode":     barcode_val or "—",
                                "AI Verdict":  result.get("status", "—"),
                                "AI Note":     result.get("recommendation", ""),
                                "Added On":    str(date.today())
                            })
                            st.success("Saved to stock_log.csv ✅")

                    except json.JSONDecodeError:
                        st.error("Could not parse AI response.")
                        st.code(raw)


# ════════════════════════════════════════════════════════════════════════════════
# TAB 2 — MANUAL ENTRY
# ════════════════════════════════════════════════════════════════════════════════
with tab2:
    st.subheader("📋 Add stock manually")
    st.write("Fill in details. AI checks if dates and shelf life are realistic for the category.")

    with st.form("entry_form", clear_on_submit=True):
        col1, col2 = st.columns(2)
        with col1:
            e_name = st.text_input("Product name *", placeholder="e.g. Paracetamol 500mg")
        with col2:
            e_cat = st.selectbox("Category *", [
                "", "Medicine", "Dairy", "Beverage",
                "Snack / Food", "Cosmetic", "Supplement", "Chemical", "Other"
            ])

        col3, col4 = st.columns(2)
        with col3:
            e_mfg = st.date_input("Manufacturing date *", value=None)
        with col4:
            e_exp = st.date_input("Expiry date *", value=None)

        col5, col6, col7 = st.columns(3)
        with col5:
            e_qty = st.number_input("Quantity (units)", min_value=1, value=1)
        with col6:
            e_sup = st.text_input("Supplier", placeholder="e.g. Sharma Distributors")
        with col7:
            e_bar = st.text_input("Barcode (optional)", placeholder="Scan or type")

        submitted = st.form_submit_button("Validate & Save to Stock", type="primary")

    if submitted:
        errors = []
        if not e_name or len(e_name.strip()) < 3:
            errors.append("Product name must be at least 3 characters.")
        if not e_cat:
            errors.append("Please select a category.")
        if e_mfg is None or e_exp is None:
            errors.append("Both manufacturing and expiry dates are required.")
        elif e_mfg >= date.today():
            errors.append("Manufacturing date cannot be today or future.")
        elif e_exp <= e_mfg:
            errors.append("Expiry must be after manufacturing date.")
        elif e_exp <= date.today():
            errors.append("Product is already expired — cannot accept.")

        if errors:
            for err in errors:
                st.error(f"❌ {err}")
        else:
            days_left = (e_exp - date.today()).days

            prompt = f"""You are a warehouse stock validation AI.
Stock entry details:
- Product: {e_name}
- Category: {e_cat}
- Manufacturing date: {e_mfg}
- Expiry date: {e_exp} ({days_left} days from today)
- Quantity: {e_qty} units
- Supplier: {e_sup or 'not specified'}

Check:
1. Is this shelf life realistic for this category?
2. Is it safe to accept (not too close to expiry for a warehouse)?
3. Any red flags?

Reply in 2-3 lines. Start with exactly: APPROVED / FLAG FOR REVIEW / REJECT"""

            with st.spinner("AI is validating..."):
                ai_reply = call_gemini(prompt)

                if ai_reply.startswith("ERROR"):
                    st.error(ai_reply)
                else:
                    upper = ai_reply.upper()
                    if upper.startswith("APPROVED"):
                        st.success(f"✅ {ai_reply}")
                        verdict = "Approved"
                    elif upper.startswith("FLAG"):
                        st.warning(f"⚠️ {ai_reply}")
                        verdict = "Flagged"
                    else:
                        st.error(f"❌ {ai_reply}")
                        verdict = "Rejected"

                    if verdict in ["Approved", "Flagged"]:
                        save_to_log({
                            "Product":     e_name,
                            "Category":    e_cat,
                            "Mfg Date":    str(e_mfg),
                            "Expiry Date": str(e_exp),
                            "Days Left":   days_left,
                            "Qty":         e_qty,
                            "Supplier":    e_sup or "—",
                            "Barcode":     e_bar or "—",
                            "AI Verdict":  verdict,
                            "AI Note":     ai_reply[:150],
                            "Added On":    str(date.today())
                        })
                        st.info("💾 Saved to stock_log.csv — check the Stock Log tab.")


# ════════════════════════════════════════════════════════════════════════════════
# TAB 3 — STOCK LOG
# ════════════════════════════════════════════════════════════════════════════════
with tab3:
    st.subheader("Stock log")

    df = load_log()

    if df.empty:
        st.info("No entries yet. Add stock from Manual Entry or Scan tab.")
    else:
        # ── Search & filter bar ───────────────────────────────────────────
        col1, col2, col3 = st.columns(3)
        with col1:
            search = st.text_input("Search product", placeholder="Type name...")
        with col2:
            cats = ["All"] + sorted(df["Category"].dropna().unique().tolist())
            filter_cat = st.selectbox("Filter by category", cats)
        with col3:
            filter_status = st.selectbox("Filter by status", [
                "All", "Valid (>30 days)", "Expiring Soon (<30 days)", "Expired"
            ])

        # Apply filters
        filtered = df.copy()
        if search:
            filtered = filtered[filtered["Product"].str.contains(search, case=False, na=False)]
        if filter_cat != "All":
            filtered = filtered[filtered["Category"] == filter_cat]
        if filter_status == "Valid (>30 days)":
            filtered = filtered[pd.to_numeric(filtered["Days Left"], errors="coerce") > 30]
        elif filter_status == "Expiring Soon (<30 days)":
            filtered = filtered[
                (pd.to_numeric(filtered["Days Left"], errors="coerce") >= 0) &
                (pd.to_numeric(filtered["Days Left"], errors="coerce") <= 30)
            ]
        elif filter_status == "Expired":
            filtered = filtered[pd.to_numeric(filtered["Days Left"], errors="coerce") < 0]

        # ── Summary metrics ───────────────────────────────────────────────
        total = len(filtered)
        expired_c  = (pd.to_numeric(filtered["Days Left"], errors="coerce") < 0).sum()
        expiring_c = ((pd.to_numeric(filtered["Days Left"], errors="coerce") >= 0) &
                      (pd.to_numeric(filtered["Days Left"], errors="coerce") <= 30)).sum()
        valid_c    = total - expired_c - expiring_c

        m1, m2, m3, m4 = st.columns(4)
        m1.metric("Total",         total)
        m2.metric("🟢 Valid",      valid_c)
        m3.metric("🟡 Expiring",   expiring_c)
        m4.metric("🔴 Expired",    expired_c)

        st.divider()

        # ── Table ─────────────────────────────────────────────────────────
        st.dataframe(
            filtered.sort_values("Days Left", ascending=True),
            use_container_width=True,
            hide_index=True
        )

        # ── Download buttons ──────────────────────────────────────────────
        col_a, col_b = st.columns(2)
        with col_a:
            csv_data = filtered.to_csv(index=False).encode("utf-8")
            st.download_button(
                "⬇️ Download CSV",
                data=csv_data,
                file_name="stock_log.csv",
                mime="text/csv"
            )
        with col_b:
            excel_buf = io.BytesIO()
            filtered.to_excel(excel_buf, index=False)
            st.download_button(
                "⬇️ Download Excel",
                data=excel_buf.getvalue(),
                file_name="stock_log.xlsx",
                mime="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
            )

        # ── Delete all ────────────────────────────────────────────────────
        if st.button("Clear entire log"):
            os.remove(CSV_FILE)
            st.rerun()


# ════════════════════════════════════════════════════════════════════════════════
# TAB 4 — DASHBOARD
# ════════════════════════════════════════════════════════════════════════════════
with tab4:
    st.subheader("Warehouse dashboard")

    df = load_log()

    if df.empty:
        st.info("Add some stock entries to see dashboard charts.")
    else:
        df["Days Left Num"] = pd.to_numeric(df["Days Left"], errors="coerce")

        # ── Top row metrics ───────────────────────────────────────────────
        total_units = pd.to_numeric(df["Qty"], errors="coerce").sum()
        expired_pct = round((df["Days Left Num"] < 0).sum() / len(df) * 100, 1)
        avg_days    = round(df["Days Left Num"].mean(), 0)

        c1, c2, c3, c4 = st.columns(4)
        c1.metric("Total SKUs",        len(df))
        c2.metric("Total Units",       int(total_units) if not pd.isna(total_units) else "—")
        c3.metric("Avg Days to Expiry",f"{int(avg_days)} days" if not pd.isna(avg_days) else "—")
        c4.metric("Expired %",         f"{expired_pct}%")

        st.divider()

        col1, col2 = st.columns(2)

        # ── Chart 1: Stock by category ────────────────────────────────────
        with col1:
            st.write("**Stock count by category**")
            cat_counts = df["Category"].value_counts()
            st.bar_chart(cat_counts)

        # ── Chart 2: Expiry status breakdown ─────────────────────────────
        with col2:
            st.write("**Expiry status breakdown**")
            def classify(d):
                if pd.isna(d): return "Unknown"
                if d < 0: return "Expired"
                if d <= 30: return "Expiring Soon"
                return "Valid"
            status_counts = df["Days Left Num"].apply(classify).value_counts()
            st.bar_chart(status_counts)

        st.divider()

        # ── Critical alerts table ─────────────────────────────────────────
        st.write("**Critical — expiring within 30 days or already expired**")
        critical = df[df["Days Left Num"] <= 30].sort_values("Days Left Num")
        if critical.empty:
            st.success("No critical items right now.")
        else:
            st.dataframe(
                critical[["Product","Category","Expiry Date","Days Left","Qty","Supplier"]],
                use_container_width=True,
                hide_index=True
            )
