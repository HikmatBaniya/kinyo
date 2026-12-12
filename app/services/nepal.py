"""Nepal's 7 provinces and 77 districts, and a best-effort match from the city a customer typed.

District names are spelled exactly as in the dashboard map (kinyo-frontend/src/lib/nepal-map.json),
so the two line up. Orders only store free text, so anything we can't place is "Unknown".
"""
import re

PROVINCES = {"1": "Koshi", "2": "Madhesh", "3": "Bagmati", "4": "Gandaki", "5": "Lumbini", "6": "Karnali", "7": "Sudurpashchim"}

DISTRICTS = {
    # Koshi
    "Bhojpur": "1", "Dhankuta": "1", "Ilam": "1", "Jhapa": "1", "Khotang": "1", "Morang": "1", "Okhaldhunga": "1",
    "Panchthar": "1", "Sankhuwasabha": "1", "Solukhumbu": "1", "Sunsari": "1", "Taplejung": "1", "Terhathum": "1", "Udayapur": "1",
    # Madhesh
    "Bara": "2", "Dhanusha": "2", "Mahottari": "2", "Parsa": "2", "Rautahat": "2", "Saptari": "2", "Sarlahi": "2", "Siraha": "2",
    # Bagmati
    "Bhaktapur": "3", "Chitawan": "3", "Dhading": "3", "Dolakha": "3", "Kabhrepalanchok": "3", "Kathmandu": "3", "Lalitpur": "3",
    "Makawanpur": "3", "Nuwakot": "3", "Ramechhap": "3", "Rasuwa": "3", "Sindhuli": "3", "Sindhupalchok": "3",
    # Gandaki
    "Baglung": "4", "Gorkha": "4", "Kaski": "4", "Lamjung": "4", "Manang": "4", "Mustang": "4", "Myagdi": "4",
    "Nawalparasi East": "4", "Parbat": "4", "Syangja": "4", "Tanahu": "4",
    # Lumbini
    "Arghakhanchi": "5", "Banke": "5", "Bardiya": "5", "Dang": "5", "Gulmi": "5", "Kapilbastu": "5", "Nawalparasi West": "5",
    "Palpa": "5", "Pyuthan": "5", "Rolpa": "5", "Rukum East": "5", "Rupandehi": "5",
    # Karnali
    "Dailekh": "6", "Dolpa": "6", "Humla": "6", "Jajarkot": "6", "Jumla": "6", "Kalikot": "6", "Mugu": "6", "Rukum West": "6",
    "Salyan": "6", "Surkhet": "6",
    # Sudurpashchim
    "Achham": "7", "Baitadi": "7", "Bajhang": "7", "Bajura": "7", "Dadeldhura": "7", "Darchula": "7", "Doti": "7",
    "Kailali": "7", "Kanchanpur": "7",
}

# Cities, towns and other spellings → district. Keys are normalised (see _norm).
_ALIASES = {
    # Kathmandu valley
    "ktm": "Kathmandu", "kathmandu": "Kathmandu", "kathmandu valley": "Kathmandu", "kirtipur": "Kathmandu", "budhanilkantha": "Kathmandu",
    "tokha": "Kathmandu", "kageshwori manohara": "Kathmandu", "gokarneshwor": "Kathmandu", "tarakeshwor": "Kathmandu",
    "chandragiri": "Kathmandu", "dakshinkali": "Kathmandu", "nagarjun": "Kathmandu", "shankharapur": "Kathmandu",
    "baneshwor": "Kathmandu", "new baneshwor": "Kathmandu", "koteshwor": "Kathmandu", "thamel": "Kathmandu", "kalanki": "Kathmandu",
    "balaju": "Kathmandu", "boudha": "Kathmandu", "chabahil": "Kathmandu", "maharajgunj": "Kathmandu", "kalimati": "Kathmandu",
    "lalitpur": "Lalitpur", "patan": "Lalitpur", "godawari": "Lalitpur", "mahalaxmi": "Lalitpur", "jawalakhel": "Lalitpur",
    "pulchowk": "Lalitpur", "satdobato": "Lalitpur", "imadol": "Lalitpur", "lagankhel": "Lalitpur",
    "bhaktapur": "Bhaktapur", "madhyapur thimi": "Bhaktapur", "thimi": "Bhaktapur", "suryabinayak": "Bhaktapur", "changunarayan": "Bhaktapur",
    # Bagmati
    "chitwan": "Chitawan", "chitawan": "Chitawan", "bharatpur": "Chitawan", "narayangarh": "Chitawan", "narayanghat": "Chitawan",
    "ratnanagar": "Chitawan", "sauraha": "Chitawan", "tandi": "Chitawan", "khairahani": "Chitawan", "kalika": "Chitawan",
    "hetauda": "Makawanpur", "makwanpur": "Makawanpur", "makawanpur": "Makawanpur",
    "kavre": "Kabhrepalanchok", "kabhre": "Kabhrepalanchok", "kavrepalanchok": "Kabhrepalanchok", "dhulikhel": "Kabhrepalanchok",
    "banepa": "Kabhrepalanchok", "panauti": "Kabhrepalanchok", "panchkhal": "Kabhrepalanchok",
    "bidur": "Nuwakot", "trishuli": "Nuwakot", "charikot": "Dolakha", "bhimeshwor": "Dolakha", "jiri": "Dolakha",
    "dhunche": "Rasuwa", "chautara": "Sindhupalchok", "sindhupalchowk": "Sindhupalchok", "melamchi": "Sindhupalchok",
    "kamalamai": "Sindhuli", "sindhulimadi": "Sindhuli", "manthali": "Ramechhap", "nilkantha": "Dhading", "dhading besi": "Dhading",
    # Gandaki
    "pokhara": "Kaski", "lekhnath": "Kaski", "kaski": "Kaski", "lakeside": "Kaski",
    "damauli": "Tanahu", "tanahun": "Tanahu", "byas": "Tanahu", "bandipur": "Tanahu", "shuklagandaki": "Tanahu", "dumre": "Tanahu",
    "waling": "Syangja", "putalibazar": "Syangja", "besisahar": "Lamjung", "gorkha": "Gorkha", "beni": "Myagdi",
    "kushma": "Parbat", "baglung": "Baglung", "jomsom": "Mustang", "chame": "Manang",
    "kawasoti": "Nawalparasi East", "gaindakot": "Nawalparasi East", "devchuli": "Nawalparasi East", "madhyabindu": "Nawalparasi East",
    "nawalpur": "Nawalparasi East",
    # Lumbini
    "butwal": "Rupandehi", "bhairahawa": "Rupandehi", "siddharthanagar": "Rupandehi", "tilottama": "Rupandehi", "lumbini": "Rupandehi",
    "devdaha": "Rupandehi", "sainamaina": "Rupandehi",
    "nepalgunj": "Banke", "kohalpur": "Banke", "gulariya": "Bardiya", "rajapur": "Bardiya",
    "ghorahi": "Dang", "tulsipur": "Dang", "lamahi": "Dang", "dang deukhuri": "Dang",
    "taulihawa": "Kapilbastu", "kapilvastu": "Kapilbastu", "krishnanagar": "Kapilbastu", "tansen": "Palpa",
    "tamghas": "Gulmi", "sandhikharka": "Arghakhanchi", "liwang": "Rolpa", "parasi": "Nawalparasi West", "ramgram": "Nawalparasi West",
    "sunwal": "Nawalparasi West", "bardaghat": "Nawalparasi West", "pyuthan": "Pyuthan",
    # Karnali
    "birendranagar": "Surkhet", "surkhet": "Surkhet", "jumla": "Jumla", "khalanga": "Jajarkot", "manma": "Kalikot", "gamgadhi": "Mugu",
    "simikot": "Humla", "dunai": "Dolpa", "salyan": "Salyan", "dailekh": "Dailekh", "musikot": "Rukum West",
    # Sudurpashchim
    "dhangadhi": "Kailali", "tikapur": "Kailali", "lamki": "Kailali", "ghodaghodi": "Kailali", "attariya": "Kailali",
    "mahendranagar": "Kanchanpur", "bhimdatta": "Kanchanpur", "belauri": "Kanchanpur", "amargadhi": "Dadeldhura",
    "dipayal": "Doti", "silgadhi": "Doti", "mangalsen": "Achham", "dasharathchand": "Baitadi", "chainpur": "Bajhang",
    "martadi": "Bajura", "khalanga darchula": "Darchula",
    # Koshi
    "biratnagar": "Morang", "urlabari": "Morang", "belbari": "Morang", "pathari": "Morang", "sundar haraincha": "Morang",
    "rangeli": "Morang", "letang": "Morang",
    "dharan": "Sunsari", "itahari": "Sunsari", "inaruwa": "Sunsari", "duhabi": "Sunsari",
    "birtamod": "Jhapa", "birtamode": "Jhapa", "damak": "Jhapa", "mechinagar": "Jhapa", "kakarbhitta": "Jhapa", "bhadrapur": "Jhapa",
    "arjundhara": "Jhapa", "shivasatakshi": "Jhapa", "gauradaha": "Jhapa", "surunga": "Jhapa",
    "ilam": "Ilam", "fikkal": "Ilam", "phidim": "Panchthar", "taplejung": "Taplejung", "phungling": "Taplejung",
    "dhankuta": "Dhankuta", "myanglung": "Terhathum", "tehrathum": "Terhathum", "khandbari": "Sankhuwasabha",
    "salleri": "Solukhumbu", "diktel": "Khotang", "gaighat": "Udayapur", "triyuga": "Udayapur", "udaypur": "Udayapur",
    "okhaldhunga": "Okhaldhunga", "siddhicharan": "Okhaldhunga", "bhojpur": "Bhojpur",
    # Madhesh
    "janakpur": "Dhanusha", "janakpurdham": "Dhanusha", "dhanusa": "Dhanusha",
    "birgunj": "Parsa", "kalaiya": "Bara", "simara": "Bara", "jitpur simara": "Bara", "nijgadh": "Bara",
    "gaur": "Rautahat", "chandrapur": "Rautahat", "malangwa": "Sarlahi", "lalbandi": "Sarlahi", "barahathwa": "Sarlahi",
    "jaleshwar": "Mahottari", "bardibas": "Mahottari", "gaushala": "Mahottari", "rajbiraj": "Saptari", "lahan": "Siraha",
    "siraha": "Siraha", "golbazar": "Siraha", "mirchaiya": "Siraha",
}

_SUFFIX = re.compile(r"\b(sub[\s-]*metropolitan|metropolitan|metro|municipality|nagarpalika|rural|city|bazaar|bazar|district|nepal|province)\b")


def _norm(s: str) -> str:
    s = re.sub(r"[^a-z ]", " ", s.lower().replace("-", " "))
    s = _SUFFIX.sub(" ", s)
    return re.sub(r"\s+", " ", s).strip()


_LOOKUP = {_norm(k): v for k, v in _ALIASES.items()} | {_norm(d): d for d in DISTRICTS}


def district_for(city: str | None) -> str | None:
    """The district a typed city most likely sits in, or None if we can't tell."""
    if not city:
        return None
    n = _norm(city)
    if not n:
        return None
    if n in _LOOKUP:
        return _LOOKUP[n]
    # "Pokhara 8", "Biratnagar, Morang", "near Butwal": try each word and each pair of words
    words = n.split()
    for size in (2, 1):
        for i in range(len(words) - size + 1):
            hit = _LOOKUP.get(" ".join(words[i:i + size]))
            if hit:
                return hit
    return None


def province_for(district: str | None) -> str | None:
    return DISTRICTS.get(district) if district else None
