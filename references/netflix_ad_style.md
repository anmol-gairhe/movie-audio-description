# Netflix-Style Audio Description (AD) Guidelines

## Core Principles

1. **Present Tense & Active Voice:** Always describe what is happening right now (`"कालीन भैया दीया थामे खड़े हैं"`, `"गुड्डू झपटकर हमला करता है"` / `"He steps into the shadows"`).
2. **Never Overlap Dialogue:** Every cue must fit strictly inside a verified non-dialogue gap with safety padding (default `0.45s`) before and after speech.
3. **Skip Blank/Black Screens:** Do not describe pure black fades or corner watermarks (`Prmovies`, channel bugs).
4. **No Camera/Meta Phrasing:** Never say `"इस तस्वीर में"`, `"फ्रेम में"`, `"हम देखते हैं"`, `"In this image"`, or `"We see"`. Describe the scene directly.
5. **Action & Emotion Over Clothing-Color Spam:**
   - Do **not** repeat shirt/pant/jacket colors on every cut (`"लाल शर्ट में आदमी"`, `"काले शर्ट में आदमी"`).
   - Mention attire only when visually or dramatically meaningful (e.g., shirtless climax fight, police uniform, blood-soaked kurta, dark sari, wheelchair).
6. **Natural Character Naming (Story-Aligned):**
   - Use verified character names when aligned with the story window and dialogue (`कालीन भैया`, `गुड्डू`, `बबलू`, `मुन्ना`, `बाऊजी`, `बीना`, `बब्बन`, etc.).
   - Never write double labels (`"कालीन भैया, एक आदमी"`).
   - Never inject character names into opening studio logos or rolling end-credit crew lists.
7. **Uncensored A-Rated Accessibility:**
   - For adult-rated films, describe fights, gunfire, blood, weapons, strangling, murder, and factual romantic/intimate bedroom scenes objectively and directly without censoring, skipping, or euphemizing (e.g., combat grappling is grappling/chokehold, never `"warmly embraces"`).
8. **Idiomatic Language & Script Purity:**
   - For Hindi AD: 100% Devanagari script (only years/numbers like `2018` in digits); avoid English-to-Hindi calques (`"भोजन प्राप्त करता है"` → `"खाना/प्रसाद लेता है"`, `"हाथ से हाथ की लड़ाई"` → `"हाथापाई/भिड़ंत"`, `"समायोजित करता है"` → `"ठीक करता है"`, `"प्रदर्शित होता है"` → `"दिखता है"`).
   - Match respectful verb forms to character age/status (`बाऊजी/कालीन भैया देखते हैं`, `गुड्डू मारता है`).
9. **Word Budget Discipline:** Keep each cue within `int(usable_slot_seconds * 2.0)` words so the narrator sounds calm, unhurried, and never collides with incoming dialogue.
