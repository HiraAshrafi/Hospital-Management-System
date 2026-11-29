"""Demo pickup points around Dhaka (approximate neighbourhood centres) and demo names."""

PICKUPS = [
    ("House 12, Road 5, Dhanmondi", 23.7461, 90.3742),
    ("Mirpur 10 Circle", 23.8069, 90.3687),
    ("Uttara Sector 4", 23.8634, 90.4004),
    ("Banani Road 11", 23.7937, 90.4043),
    ("Mohakhali DOHS", 23.7809, 90.3936),
    ("Farmgate", 23.7577, 90.3897),
    ("Bashundhara R/A, Block C", 23.8156, 90.4290),
    ("Badda Link Road", 23.7802, 90.4249),
    ("Rampura TV Gate", 23.7643, 90.4221),
    ("Malibagh", 23.7488, 90.4141),
    ("Jatrabari", 23.7104, 90.4349),
    ("Chawkbazar, Old Dhaka", 23.7176, 90.3965),
    ("Mohammadpur Town Hall", 23.7600, 90.3600),
    ("Shyamoli Square", 23.7743, 90.3657),
    ("Khilgaon Taltola", 23.7513, 90.4262),
    ("Motijheel C/A", 23.7330, 90.4172),
    ("Tejgaon Industrial Area", 23.7633, 90.3994),
    ("Baridhara DOHS", 23.8129, 90.4152),
    ("Gulshan 1 Circle", 23.7806, 90.4167),
    ("Agargaon", 23.7779, 90.3800),
]

FIRST = ["Rahim", "Karim", "Jamal", "Sabbir", "Monir", "Rubel", "Shahin", "Alamgir", "Kawsar", "Rasel",
         "Nasima", "Shapla", "Rina", "Momena", "Taslima", "Ayesha", "Hasina", "Parvin", "Selina", "Rokeya"]
LAST = ["Mia", "Hossain", "Sheikh", "Ali", "Uddin", "Khatun", "Begum", "Akter", "Sarker", "Molla"]


def phone(rng):
    return f"+880 1{rng.choice('3456789')}{rng.randint(10000000, 99999999)}"
