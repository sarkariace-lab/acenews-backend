"""Correct Hindi must pass the figure and name checks, and wrong Hindi must not.

Every line is an ordinary newspaper rendering. Before December 2026 one in six of
them was rejected, which cost good articles, mostly in the last step before the audit.
"""

import pytest

from acenews import facts as F, study

FIGURES = [
    ("The deal is worth Rs 350 crore.", "यह सौदा 350 करोड़ रुपये का है।"),
    ("The deal is worth ₹350 crore.", "यह सौदा ₹350 करोड़ का है।"),
    ("Japan plans a $410 billion overhaul.", "जापान 410 अरब डॉलर का सुधार कर रहा है।"),
    ("Japan plans a $410 billion overhaul.", "जापान 410 बिलियन डॉलर का सुधार कर रहा है।"),
    ("It collected Rs 3.33 lakh crore in excise.", "इसने 3.33 लाख करोड़ रुपये का उत्पाद शुल्क वसूला।"),
    ("Exports rose to USD 61.57 million.", "निर्यात 61.57 मिलियन अमेरिकी डॉलर हो गया।"),
    ("Exports rose to $61.57 million.", "निर्यात 6.157 करोड़ डॉलर हो गया।"),
    ("Output fell by 5 million tonnes.", "उत्पादन 50 लाख टन घटा।"),
    ("Output fell by 5 million tonnes.", "उत्पादन 5 मिलियन टन घटा।"),
    ("The rate fell to 6.25 per cent.", "दर घटकर 6.25 प्रतिशत हो गई।"),
    ("The rate fell to 6.25%.", "दर घटकर 6.25 फीसदी हो गई।"),
    ("Between 3 and 7 years of age", "3 से 7 वर्ष की आयु"),
    ("Children aged 3-7 years", "3-7 साल के बच्चे"),
    ("It will apply from January 4.", "यह 4 जनवरी से लागू होगा।"),
    ("It will apply from 4 January 2027.", "यह 4 जनवरी, 2027 से लागू होगा।"),
    ("FY 2025-26 saw growth", "वित्त वर्ष 2025-26 में वृद्धि हुई"),
    ("Growth rose in FY26", "वित्त वर्ष 2026 में वृद्धि हुई"),
    ("The Court has 38 judges.", "न्यायालय में 38 न्यायाधीश हैं।"),
    ("Two judges took oath.", "दो न्यायाधीशों ने शपथ ली।"),
    ("About 40 percent of exports", "लगभग 40 प्रतिशत निर्यात"),
    ("Article 356 was used", "अनुच्छेद 356 का उपयोग हुआ"),
    ("The first phase covers 25 sites.", "पहले चरण में 25 स्थल शामिल हैं।"),
    ("The 21st century", "21वीं सदी"),
    ("the 93rd meeting", "93वीं बैठक"),
    ("1.5 degrees Celsius", "1.5 डिग्री सेल्सियस"),
    ("The ozone hole reached 10 million square miles.", "ओजोन छिद्र 1 करोड़ वर्ग मील तक पहुंचा।"),
    ("It covers 22.8 million square kilometres.", "यह 2.28 करोड़ वर्ग किलोमीटर में फैला है।"),
    ("about 3,000 people", "लगभग 3000 लोग"),
    ("about 3,000 people", "लगभग तीन हजार लोग"),
    ("nearly 1.4 billion people", "लगभग 140 करोड़ लोग"),
    ("nearly 1.4 billion people", "लगभग 1.4 अरब लोग"),
    ("half of the 468 courts", "468 अदालतों में से आधी"),
    ("The 73rd Amendment of 1992", "1992 का 73वां संशोधन"),
    ("over 400,000 pending cases", "4 लाख से अधिक लंबित मामले"),
    ("over 400,000 pending cases", "4,00,000 से अधिक लंबित मामले"),
    ("Rs 6 crore reward", "6 करोड़ रुपये का इनाम"),
    ("₹1 lakh from ₹2 lakh", "₹2 लाख से घटाकर ₹1 लाख"),
    ("It costs 12.5 lakh rupees", "इसकी लागत 12.5 लाख रुपये है"),
    ("The 26/11 attacks", "26/11 हमले"),
    ("In 2025, the figure was 5,266.", "2025 में यह आंकड़ा 5,266 था।"),
    ("a 1,200 km range", "1,200 किमी की रेंज"),
    ("a 1,200-km range", "1,200 किलोमीटर की रेंज"),
    ("150 basis points", "150 आधार अंक"),
    ("At 11 am on December 23", "23 दिसंबर को सुबह 11 बजे"),
    ("Mach 5 speed", "मैक 5 की गति"),
    ("Women hold 33% seats, 10 of 30", "महिलाओं के पास 33% सीटें हैं, 30 में से 10"),
    ("India's GDP grew 8.2% in Q2 FY26.", "वित्त वर्ष 26 की दूसरी तिमाही में भारत की जीडीपी 8.2% बढ़ी।"),
    ("India's GDP grew 8.2% in Q2FY26.", "वित्त वर्ष 2026 की दूसरी तिमाही में भारत की जीडीपी 8.2 प्रतिशत बढ़ी।"),
    ("since the 1990s", "1990 के दशक से"), ("in his 80s", "80 के दशक में"),
    ("The G20 summit met.", "जी20 शिखर सम्मेलन हुआ।"), ("COP30 ended.", "कॉप30 समाप्त हुआ।"),
    ("The T20 World Cup", "टी20 विश्व कप"), ("a 25-year-old athlete", "25 वर्षीय खिलाड़ी"),
    ("a three-day visit", "तीन दिवसीय यात्रा"), ("the 14th Five-Year Plan", "14वीं पंचवर्षीय योजना"),
    ("Winds of 130 kmph", "130 किलोमीटर प्रति घंटे की हवाएं"), ("a rise of 0.5 percentage points", "0.5 प्रतिशत अंक की वृद्धि"),
    ("cut by 25 basis points", "25 आधार अंकों की कटौती"), ("500 GW of capacity by 2030", "2030 तक 500 गीगावाट क्षमता"),
    ("1,200 MWh storage", "1,200 मेगावाट-घंटे का भंडारण"), ("3.2 million tons", "32 लाख टन"),
    ("12 million metric tonnes", "1.2 करोड़ मीट्रिक टन"), ("€5 billion", "5 अरब यूरो"), ("a 10 trillion yen budget", "10 ट्रिलियन येन का बजट"),
    ("Rs 1.5 lakh", "डेढ़ लाख रुपये"), ("2.5 years", "ढाई साल"), ("33 per cent", "तैंतीस प्रतिशत"),
    ("on December 22, 2026", "22 दिसंबर 2026 को"), ("Section 144", "धारा 144"), ("Rs 5-7 lakh", "5 से 7 लाख रुपये"),
    ("Rs 5-7 lakh", "5-7 लाख रुपये"), ("two of the three bills", "तीन में से दो विधेयक"), ("$1.2 trillion", "1.2 लाख करोड़ डॉलर"),
    ("$100 billion", "100 अरब अमेरिकी डॉलर"), ("$100 billion", "10,000 करोड़ डॉलर"), ("A $2-million grant", "20 लाख डॉलर का अनुदान"),
    ("50 kg of gold", "50 किलो सोना"), ("Rs 2,000-crore scheme", "2,000 करोड़ रुपये की योजना"), ("a 5-0 win", "5-0 से जीत"),
    ("at 6.30 pm", "शाम 6.30 बजे"), ("the 2026-27 budget", "2026-27 का बजट"), ("FY 2026-27", "वित्त वर्ष 2026-27"),
]
WRONG_FIGURES = [
    ("The deal is worth Rs 350 crore.", "यह सौदा 350 लाख रुपये का है।"), ("The deal is worth $350 million.", "यह सौदा 35 करोड़ रुपये का है।"),
    ("8.2% growth", "8.5% वृद्धि"), ("Exports fell 5 million tonnes", "निर्यात 5 लाख टन घटा"), ("in 2025", "2026 में"),
    ("25 basis points", "25 प्रतिशत"), ("on 22 December", "23 दिसंबर को"), ("FY26", "वित्त वर्ष 2027"), ("a three-day visit", "चार दिवसीय यात्रा"),
    ("The G20 summit", "जी7 शिखर सम्मेलन 2026"), ("500 MW", "500 गीगावाट"), ("Rs 5-7 lakh", "5 से 9 लाख रुपये"), ("100 miles", "100 किलोमीटर"),
]
NAMES = [
    ("Lok Sabha","लोकसभा ने विधेयक पारित किया"),
    ("Lok Sabha","लोक सभा ने विधेयक पारित किया"),
    ("Rajya Sabha","राज्यसभा में बहस"),
    ("Narendra Modi","नरेंद्र मोदी ने कहा"),
    ("Piyush Goyal","पीयूष गोयल ने कहा"),
    ("Antonio Guterres","एंटोनियो गुटेरेस"),
    ("Secretary-General Antonio Guterres","महासचिव एंटोनियो गुटेरेस"),
    ("Raju Navghare","राजू नवघरे"),
    ("Paris Olympics","पेरिस ओलंपिक"),
    ("Droupadi Murmu","द्रौपदी मुर्मू"),
    ("Nirmala Sitharaman","निर्मला सीतारमण"),
    ("Bhupender Yadav","भूपेंद्र यादव"),
    ("Pacific Ocean","प्रशांत महासागर"),
    ("Uttar Pradesh","उत्तर प्रदेश"),
    ("Andhra Pradesh","आंध्र प्रदेश"),
    ("Tamil Nadu","तमिलनाडु"),
    ("West Bengal","पश्चिम बंगाल"),
    ("Himachal Pradesh","हिमाचल प्रदेश"),
    ("Jammu and Kashmir","जम्मू-कश्मीर"),
    ("Sri Lanka","श्रीलंका"),
    ("Al Jazeera","अल जजीरा"),
    ("Donald Trump","डोनाल्ड ट्रंप"),
    ("US President Donald Trump's","अमेरिकी राष्ट्रपति डोनाल्ड ट्रंप"),
    ("Justice Surya Kant","न्यायमूर्ति सूर्यकांत"),
    ("Gyanesh Kumar","ज्ञानेश कुमार"),
    ("Volodymyr Zelenskyy","वोलोदिमिर ज़ेलेंस्की"),
    ("Catherine Pollard","कैथरीन पोलार्ड"),
    ("Jitendra Singh","जितेंद्र सिंह"),
    ("Rajnath Singh","राजनाथ सिंह"),
    ("Ashwini Vaishnaw","अश्विनी वैष्णव"),
    ("Mallikarjun Kharge","मल्लिकार्जुन खरगे"),
    ("Shivraj Singh Chouhan","शिवराज सिंह चौहान"),
    ("Sanjay Malhotra","संजय मल्होत्रा"),
    ("Greater Noida","ग्रेटर नोएडा"),
    ("Bay of Bengal","बंगाल की खाड़ी"),
    ("Khelo India","खेलो इंडिया"),
    ("Operation Sindoor","ऑपरेशन सिंदूर"),
    ("Bharat Ratna","भारत रत्न"),
    ("Raksha Mantri","रक्षा मंत्री"),
    ("Xi Jinping","शी जिनपिंग ने कहा"),
    ("Michael Debabrata","माइकल देबब्रत"),
    ("Ashok Gehlot","अशोक गहलोत"),
    ("Shubman Gill","शुभमन गिल"),
    ("Giorgia Meloni","जॉर्जिया मेलोनी"),
    ("Emmanuel Macron","इमैनुएल मैक्रों"),
    ("Keir Starmer","कीर स्टार्मर"),
    ("Benjamin Netanyahu","बेंजामिन नेतन्याहू"),
    ("Vladimir Putin","व्लादिमीर पुतिन"),
    ("Hakainde Hichilema","हाकाइंडे हिचिलेमा"),
    ("Jordan and Israel","जॉर्डन और इज़राइल"),
    ("US and Israel","अमेरिका और इज़रायल"),
    ("Women's Empowerment","महिला सशक्तिकरण"),
    ("Public Services","लोक सेवाएं"),
    ("Navi Mumbai","नवी मुंबई"),
    ("Kumbh Mela","कुंभ मेला"),
    ("Smriti Mandhana","स्मृति मंधाना"),
    ("Neeraj Chopra","नीरज चोपड़ा"),
    ("D Gukesh","डी गुकेश"),
    ("Siang Dam","सियांग बांध"),
    ("Mohammed Siraj","मोहम्मद सिराज"),
    ("El Niño","अल नीनो"),
    ("Ursula von der Leyen","उर्सुला वॉन डेर लेयेन"),
    ("Nitin Gadkari","नितिन गडकरी"),
    ("Hardeep Singh Puri","हरदीप सिंह पुरी"),
    ("Chandrababu Naidu","चंद्रबाबू नायडू"),
    ("Revanth Reddy","रेवंत रेड्डी"),
    ("Siddaramaiah Gowda","सिद्धारमैया गौड़ा"),
    ("Yogi Adityanath","योगी आदित्यनाथ"),
    ("Himanta Biswa Sarma","हिमंत बिस्वा सरमा"),
    ("Muhammad Yunus","मुहम्मद यूनुस"),
    ("Sheikh Hasina","शेख हसीना"),
    ("Anura Kumara Dissanayake","अनुरा कुमारा दिसानायके"),
    ("Sergei Lavrov","सर्गेई लावरोव"),
    ("Marco Rubio","मार्को रुबियो"),
    ("Scott Bessent","स्कॉट बेसेंट"),
    ("Pushkar Singh Dhami","पुष्कर सिंह धामी"),
    ("Great Nicobar","ग्रेट निकोबार"),
    ("Bhopal Gas","भोपाल गैस"),
    ("Indian Ocean","हिंद महासागर"),
    ("Arabian Sea","अरब सागर"),
    ("Mediterranean Sea","भूमध्य सागर"),
    ("Strait of Hormuz","होर्मुज जलडमरूमध्य"),
    ("Kaziranga National Park","काजीरंगा राष्ट्रीय उद्यान"),
    ("Corbett Tiger Reserve","कॉर्बेट टाइगर रिजर्व"),
]
SWAPPED_NAMES = [
    ("Narendra Modi","राहुल गांधी ने कहा"),
    ("Asha Rao","अमित कुमार"),
    ("Shubman Gill","रोहित शर्मा"),
    ("Xi Jinping","व्लादिमीर पुतिन"),
    ("Justice Surya Kant","न्यायमूर्ति बी आर गवई"),
    ("West Bengal","पश्चिम एशिया"),
    ("North Korea","दक्षिण कोरिया"),
    ("President Murmu","राष्ट्रपति मुइज्जू"),
    ("Pacific Ocean","अटलांटिक महासागर"),
    ("Arabian Sea","लाल सागर"),
]


@pytest.mark.parametrize("en, hi", FIGURES)
def test_ordinary_rendering_of_figures_is_accepted(en, hi):
    assert F.parallel(en, hi)


@pytest.mark.parametrize("en, hi", WRONG_FIGURES)
def test_changed_figure_unit_or_date_is_caught(en, hi):
    assert not F.parallel(en, hi)


@pytest.mark.parametrize("en, hi", NAMES)
def test_ordinary_spelling_of_a_name_is_recognised(en, hi):
    assert F.translated_name(en, hi)


@pytest.mark.parametrize("en, hi", SWAPPED_NAMES)
def test_another_name_is_not_accepted(en, hi):
    assert not F.translated_name(en, hi)


def test_headline_phrases_are_not_protected_as_names():
    source = (
        "Shares of Welspun Corp rose after both houses cleared the bill. The cabinet approves such "
        "schemes every year. Prime Minister Narendra Modi met Droupadi Murmu in New Delhi. "
        "Welspun Corp said the shares of the company will be listed abroad."
    )
    names = F.freeze("Cabinet Approves Scheme as Both Houses Clear Bill", source)["names"]
    assert "Welspun Corp" in names
    assert not {"Both Houses", "Cabinet Approves Scheme", "Shares of Welspun Corp"} & set(names)


def test_punctuation_is_repaired_without_touching_words():
    assert study.tidy_hindi("यह योजना लागू हुई |") == "यह योजना लागू हुई।"
    assert study.tidy_hindi("मंत्री ने “नई” योजना बताई") == "मंत्री ने नई योजना बताई।"
    assert study.tidy_hindi(["2026 में लागू"]) == ["2026 में लागू"]
    assert study.tidy_hindi("शीर्षक", False) == "शीर्षक"


def test_literal_translations_are_replaced():
    # Seen in 15 of 42 live articles.
    assert study.tidy_hindi("एक सामान्य जाल यह मान लेना है कि सभी रॉकेट पुन: प्रयोज्य हैं।") == (
        "एक आम गलती यह मान लेना है कि सभी रॉकेट पुन: प्रयोज्य हैं।"
    )
    assert study.tidy_hindi(["वह श्रीलंका में उच्च आयुक्त हैं"]) == ["वह श्रीलंका में उच्चायुक्त हैं"]
    # Millets are more than bajra, which is pearl millet.
    assert study.tidy_hindi("भारतीय बाजरा निर्यात बढ़ा", False, "Indian millet exports rise") == "भारतीय श्री अन्न निर्यात बढ़ा"
    assert study.tidy_hindi("बाजरे की खेती", False, "Farming of pearl millet") == "बाजरे की खेती"
    assert study.tidy_hindi("बाजरा और रागी", False, "Millets such as bajra and ragi") == "बाजरा और रागी"
    # A net stays a net.
    assert study.tidy_hindi("मछुआरों ने सामान्य जालों से मछली पकड़ी।") == "मछुआरों ने सामान्य जालों से मछली पकड़ी।"
