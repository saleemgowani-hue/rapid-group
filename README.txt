RAPID GROUP LR - Parcel Booking / LR, Bill, Reports aur Truck Report
SSG Softech Solution

LAPTOP PAR CHALANA (Windows)
1. Python 3.11 ya naya install karein (python.org) - "Add Python to PATH" zaroor tick karein.
2. ZIP extract karein, run.bat par double-click karein. Pehli baar internet chahiye (2-5 minute).
3. Notepad khulega: GEMINI_API_KEY daal kar save karein (sirf voice ke liye zaroori).
4. Browser mein app khulegi - pehli baar Admin ID aur password banayein.
5. Desktop icon: "Shortcut to Desktop.bat" chalayein.
Saara data isi folder ki lr.db file mein hai - iska backup lete rahein.

TRUCK REPORT (naya)
- LR banate waqt Truck No. bharein, ya khaali chhod dein.
- Menu > Truck Report > "LR ko truck mein chadhayein": truck number, loading date, driver bharkar kai LR ek saath chunein.
- Phir truck number chunte hi us trip ki saari LR: sender, receiver, sheher, material, units, weight, e-way bill, To Pay.
- PDF, Excel aur Print. "Bhada / amount dikhayein" hata dein to report bina rate ke banegi (driver ko dene ke liye).
- Galti se chadhi LR neeche se utaar sakte hain.

USERS AUR BRANCHES
- Login User ID + password se. Pehli baar Admin ID banti hai (purane software mein: User ID admin, password wahi purana).
- Admin: Menu > Users / Branches mein branch aur user banata hai, password badalta hai, ID band karta hai. Upar 'Kis branch ka data?' se ek ya sabhi branch dekhta hai.
- User: sirf apni branch ki LR, bill, party, payment aur report dekhta aur badalta hai. Company Details, Backup aur Users page sirf admin ke hain.
- Users / Branches page par admin kisi user ke liye 'Sabhi branch ki LR dekhne ki chhoot' ON / OFF kar sakta hai. ON hone par bhi wo doosri branch ki LR sirf dekh aur print kar sakta hai.
- Purana saara data Head Office ka maana jaata hai. Admin LR edit karke uski branch badal sakta hai.
- Branch ko apna RGP / Bill prefix dein to uski alag ginti chalti hai. Na dein to sab branch ek hi ginti se number leti hain.
- Backup file mein users aur password nahi jaate.

PARTY PAYMENT REPORT
- Menu > Party Payment Report: har party ka kul rakam, kitna aaya, kitna baaki, aakhri payment. Aaj tak ka, ya Daily / Weekly / Monthly.
- Party chunein to LR-wise aaya / baaki dikhta hai. Payment sabse purani baaki LR mein pehle katta hai.
- Payment aur purana bakaya yahin se bhi likh sakte hain. Hisab Party Ledger wala hi hai.

CONSIGNMENT REPORT
- Menu > Consignment Report: samay, client ka type (Individual / Corporate) aur client chunein. PDF, Excel, Print, WhatsApp Web.
- GST number wali party Corporate maani jaati hai, baaki Individual. Parties page par badal sakte hain.
- Status: truck mein chadhi ho to "Loaded" aur date, warna "Booked".
- Kya dikhana hai: Parties page par client banate waqt 'Hamara details sharing protocol' ya 'Client ki zaroorat' chunein. Client ki zaroorat ho to Amount, Sender, Weight waghera ke tick lagayein.
- Company ka protocol Company Details page par ek baar set hota hai. Shuru mein Amount aur Payment type band hain.
- Report page par Amount sirf us baar ke liye on / off ho sakta hai. Bhada sirf us LR ka dikhta hai jo wahi client deta hai.

PARTY LEDGER
- Menu > Party Ledger: Sender, Receiver ya Bill To mein se party chunein, phir Daily / Weekly / Monthly / Apni dates.
- PDF, Excel, Print. "WhatsApp Web par bhejein": online app mein message ke saath link jaata hai, party usse PDF aur Excel download karti hai (90 din).
- Laptop version mein file download hoti hai aur chat khulti hai; file WhatsApp mein khud lagani hoti hai.
- Bhada kiske khaate mein: bill bana ho to bill wali party; warna To Pay = Receiver, Paid = Sender, TBB = Bill To.
- Party se paisa mile to usi page par "Payment ki entry" karein. LR ka Advance / Paid apne aap aata hai.

LR (RGP)
- Mic / voice file / type karke "Form bharein", ya haath se bharein. Sender, Receiver, From, To ke dropdown hain.
- Party ek baar save hone par mobile, address, city, GST No agli baar apne aap aate hain.
- Total = saare charges ka jod. Balance = Total - Advance. Payment "Paid" ho aur Advance khaali ho to Balance 0.
- Weight, Rate aur Driver LR par nahi chhapte (Rapid Group ke format mein inke khane nahi hain) - Bill / Truck Report mein aate hain.
- 1 ya 4 copy (Sender / Receiver / Driver / Office). Gujarati ya Hindi mein likha hua bhi chhapta hai.

BAAKI
- Saved LR: khojein, edit karein, dobara PDF. Bill: ek ya kai LR ka ek bill, RCM 5% ya Non GST. Saved Bills, Parties, LR Register (Excel), Reports (Day / Month-wise Excel).
- Bank details, digital signature aur stamp khaali hain: Company Details page par daalein, tab bill par aayenge.
- Company Details mein "Pehla RGP number" aur "Pehla bill number" apni purani book ke hisaab se rakhein.

ONLINE (mobile se chalane ke liye)
- Ye saari files (fonts folder ke saath) GitHub par daalein, Streamlit Cloud par app banayein, SUPABASE_SETUP.txt follow karein.
- secrets.toml aur lr.db GitHub par kabhi na daalein.
- Online hone par LR ka QR scan karte hi LR khulti hai. Laptop version mein QR se LR ki details ka text aata hai.
