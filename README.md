# Offline Store Manager

A Windows desktop application for managing a small grocery store. It is designed to work offline on a single PC, with Owner and Cashier roles.

> Status: project skeleton. No features are implemented yet.

## Technologies

- Python
- PySide6
- SQLite (included with Python)

## Project structure

```
offline-store-manager/
├── README.md
├── requirements.txt
├── src/
│   └── store_manager/
│       ├── main.py        # Application entry point
│       ├── ui.py          # Screens, navigation and dialogs
│       ├── database.py    # SQLite connection, setup and operations
│       ├── auth.py        # Authentication, users and permissions
│       ├── inventory.py   # Products, stock and stock movements
│       ├── sales.py       # Checkout, receipts and refunds
│       └── reports.py     # Sales history, profit and exports
└── tests/
    └── test_database.py   # Database tests
    └── test_auth.py       # Auth tests
    └── test_inventory.py  # Inventory tests
```

## Installation (Windows)

1. Install [Python](https://www.python.org/downloads/windows/) (3.10 to 3.15).
2. Extract the project and open PowerShell in the `offline-store-manager` folder.
3. Create and activate a virtual environment:

   ```powershell
   py -m venv .venv
   .venv\Scripts\Activate.ps1
   ```

   If PowerShell blocks the activation script, run this first, then activate again:

   ```powershell
   Set-ExecutionPolicy -Scope Process -ExecutionPolicy RemoteSigned
   ```

4. Install the requirements:

   ```powershell
   python -m pip install -r requirements.txt
   ```

## Running

Once `main.py` is implemented, run it from the project root:

```powershell
$env:PYTHONPATH = "src"
python -m store_manager.main
```

## Git and GitHub

Create an empty repository on GitHub (without a README, `.gitignore` or license), then run:

```powershell
git init
git add .
git commit -m "Initial project skeleton"
git branch -M main
git remote add origin https://github.com/<your-username>/offline-store-manager.git
git push -u origin main
```
