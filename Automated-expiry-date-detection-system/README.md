# AI Expiry Detection & Stock Management

A warehouse-focused stock management tool that uses Google Gemini AI to automatically detect product expiry dates from images and validate manual stock entries.

---

## Features

- Scan product label photos — AI detects expiry and manufacturing dates automatically
- Barcode scanning from uploaded images using pyzbar
- Manual stock entry with real-time AI validation
- Prevents wrong data entry by checking if shelf life is realistic for the product category
- Stock log saved to CSV so data persists after every restart
- Download stock log as CSV or Excel
- Dashboard with expiry status breakdown and critical alerts

---

## Project Structure

```
expiry-detector/
├── app.py              # Main Streamlit application
├── .env                # Your API key (never commit this)
├── .gitignore
├── requirements.txt
└── stock_log.csv       # Auto-created when first entry is added
```

---

## Requirements

- Python 3.9 or higher
- Google Gemini API key (free at aistudio.google.com)

---

## Setup

### 1. Clone the repository

```bash
git clone https://github.com/Gopesh277/automated-expiry-date-detection-system
cd expiry-detector
```

### 2. Install dependencies

```bash
pip install -r requirements.txt
```

### 3. Get a Gemini API key

1. Go to https://aistudio.google.com
2. Sign in with your Google account
3. Click Get API Key and create a new key

### 4. Create your .env file

Create a file named `.env` in the project root:

```
GEMINI_API_KEY=paste-your-key-here
```

### 5. Run the app

```bash
streamlit run app.py
```

The app opens at http://localhost:8501

---

## Usage

### Scan and Detect tab

Upload a photo of any product label. The AI will read the expiry date, manufacturing date, confidence level, and give a recommendation. Barcodes in the image are also detected automatically.

### Manual Entry tab

Fill in product details manually. Before saving, the AI checks whether the shelf life is realistic for the selected category. For example, dairy expiring in 3 years or medicine expiring in 1 month will be flagged automatically.

### Stock Log tab

All validated entries are stored here. You can search, filter by category or status, and download the full log as CSV or Excel.

### Dashboard tab

Shows a summary of total SKUs, units, average days to expiry, and expired percentage. Includes bar charts by category and expiry status, plus a critical alerts table for items expiring within 30 days.

---

## Dependencies

```
streamlit
google-generativeai
python-dotenv
pillow
pandas
openpyxl
pyzbar
opencv-python-headless
```

---

## API Limits

This app uses the Gemini free tier. If you hit a quota error:

- Switch the model in app.py from gemini-2.0-flash to gemini-2.0-flash-lite
- Or create a new API key at aistudio.google.com/apikey
- Free tier resets daily at midnight Pacific time

---

## Notes

- The stock_log.csv file is created automatically in your project folder on the first entry
- Do not commit your .env file or stock_log.csv to version control
- Barcode scanning requires zbar system library to be installed on your OS (see pyzbar docs)

---

## License

MIT
