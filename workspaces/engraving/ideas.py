"""Hand-written video ideas. They work without any AI key and show the AI which quality is expected."""

LOOK = ("Photorealistic vertical 9:16 film still, natural light, shallow depth of field, warm and quiet mood, real skin texture. "
        "The watch strap is black leather with white stitching, a silver pin buckle and a plain light tan leather inside, exactly like "
        "in the reference photos. ")
END = " Adults only. No logos and no other text anywhere in the picture."
STILL = " The strap and its engraving stay sharp and do not change shape. No cuts. No dialogue, no on-screen text."


def idea(theme, title, engraving, scene, motion, lines, caption):
    return {"theme": theme, "title": title, "engraving": engraving,
            "image_prompt": f'{LOOK}{scene} Burned into the light tan inside in small, clean, dark brown letters, it reads exactly: "{engraving}".{END}',
            "motion": motion + STILL, "lines": "\n".join(lines), "caption": caption}


IDEAS = [
    idea("Couples", "The side nobody sees", "Come home to me",
         "Early morning hallway. A man in a work shirt has just taken off his watch and turned the strap over in his hands. "
         "Close-up of his hands, the inside of the strap faces the camera. Behind him, out of focus, a woman leans in the kitchen doorway.",
         "His thumb slowly moves along the leather and stops beside the words. He breathes out and smiles a little. Behind him the woman "
         "looks up. The camera moves in very slowly. Sound: a quiet kitchen, a kettle in the distance.",
         ["Everyone sees the watch.", "Nobody sees this side.", "That part is only for him."],
         "Some words are not meant for everyone. What would you hide on the inside? #couplegoals #engraved #giftforhim"),
    idea("Long distance", "Two time zones", "Same moon",
         "Night, a window seat on a train. A young woman rests her wrist on the table, her watch open beside a paper coffee cup, "
         "the strap folded back so the inside faces the camera. City lights blur outside the window.",
         "Lights from outside pass over the leather, one after another. She touches the strap and looks up at the night sky through the "
         "glass. The camera drifts slowly sideways. Sound: soft train rhythm.",
         ["It's 23:40 here.", "It's already tomorrow where he is.", "But we look at the same moon."],
         "For everyone who loves someone in another time zone. Send this to them. #longdistance #ldr #engravedgift"),
    idea("Anniversary", "Ten years of small things", "Still us",
         "Sunday breakfast table with crumbs, two mugs and folded newspaper. An older couple's hands rest close together. His worn watch lies "
         "between them with the strap turned over, the inside facing the camera. Soft window light.",
         "Steam rises from a mug. Her hand slides over and rests on his. The sunlight on the table grows slowly brighter. "
         "The camera lowers gently toward the strap. Sound: birds outside, a spoon in a cup.",
         ["No big speech.", "No roses this year.", "Just two words he wears every day."],
         "Love gets quieter. It does not get smaller. #anniversarygift #marriedlife #engraved"),
    idea("Parents", "What her father kept", "Dad, take it slow",
         "A workshop with wood shavings and evening sun. A father around sixty with working hands holds his watch up to the light, the strap "
         "turned over toward the camera. His adult daughter stands beside him, out of focus, hands in her jacket pockets.",
         "Dust moves through the sunlight. He tilts the strap to read it, stops, and looks at his daughter. She shrugs and smiles. "
         "Slow push in. Sound: a quiet workshop, distant birds.",
         ["He taught me to work hard.", "Now I get to tell him", "to take it slow."],
         "He would never buy this for himself. #giftfordad #fatheranddaughter #engravedgift"),
    idea("Wedding", "Ten minutes before", "For every hour",
         "A calm room before a wedding. A groom in a white shirt sits at the edge of a bed, jacket beside him, holding a watch with the strap "
         "open. The inside of the strap faces the camera. A small folded note lies next to him.",
         "He reads the strap, lowers his head for a moment, then presses the watch against his chest. A curtain moves in the wind. "
         "The camera moves slowly closer. Sound: muffled voices from another room.",
         ["Ten minutes before the wedding.", "She sent a box to his room.", "He needed a moment."],
         "The gift he will wear on every ordinary day after this one. #weddinggift #groom #weddingmorning"),
    idea("For yourself", "A promise on your wrist", "Breathe",
         "Morning by a lake, mist over the water. A woman in running clothes sits on a wooden jetty and closes her watch. The strap is half "
         "open and the inside faces the camera.",
         "Mist drifts over the water. Her shoulders drop as she breathes out. She closes the strap over the word, so it disappears against "
         "her skin. Slow orbit around her hands. Sound: water, light wind.",
         ["One word.", "Nobody else knows it's there.", "She reads it when it gets loud."],
         "Which word would you need today? #selflove #smallreminders #engraved"),
    idea("Couples", "After the argument", "You are my now",
         "A dim living room at night with one lamp on. A watch lies on the sofa arm with the strap turned over toward the camera. A man sits "
         "at one end of the sofa and a woman at the other end, both out of focus, with space between them.",
         "The lamp light flickers slightly. He looks at the strap, then moves across the sofa until their shoulders touch. The focus stays on "
         "the strap, the couple stays soft in the background. Sound: rain on the window.",
         ["We still argue about nothing.", "Then I take my watch off", "and I remember."],
         "Not every love story is loud. #relationships #couples #thoughtfulgift"),
    idea("Friendship", "The day she moved away", "Be brave, you",
         "An empty flat with moving boxes and afternoon sun on a wooden floor. Two adult friends sit on the floor. One holds a watch with the "
         "strap open toward the camera, the other leans her head on her shoulder.",
         "Dust floats in the sunlight. The friend with the watch turns the strap toward herself, laughs and wipes her eye. "
         "Slow push in on the strap. Sound: an echoing empty room.",
         ["She packed her whole life in nine boxes.", "I put one thing in her pocket.", "For the first day without me."],
         "Tag the friend who lives too far away now. #bestfriends #movingaway #engravedgift"),
]
THEMES = ["Surprise me", *dict.fromkeys(i["theme"] for i in IDEAS)]
