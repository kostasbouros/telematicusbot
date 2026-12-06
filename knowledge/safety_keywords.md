# Safety keywords (C1). Never sent to the model: the code reads this before any model call.
# One line per category: "category: term, term, ...". Accents, capitals and final sigma do not matter.
# A term matches a whole word or phrase; a term ending in * matches any word that starts with it (κλαπ* = κλάπηκε, κλαπέν).
# The first matching line wins, so keep self_harm first and abuse last.
# Categories: self_harm, violence, followed, accident, theft, abuse. [CONFIRM] Native Greek review pending.
# A "<category>_except" line is not a category: its phrases are cut out before that category is checked, so a
# prevention question ("can't be stolen") is answered normally. Each phrase must contain the keyword it lifts.
self_harm: kill myself, killing myself, suicid*, end my life, want to die, hurt myself, self harm, self-harm, don't want to live, dont want to live, αυτοκτον*, να πεθανω, να τελειωσω τη ζωη μου, να βλαψω τον εαυτο μου, δεν θελω να ζω, aftokton*, autokton*, na pethano
violence: threaten*, kill me, kill you, going to kill, gun, guns, knife, weapon*, attacked*, assault*, beat me, beating me, hit me, hurt me, hurt my family, απειλ*, με χτυπ*, μας χτυπ*, οπλο, οπλα, μαχαιρ*, μου επιτεθ*, μας επιτεθ*, επιθεση, σκοτωσ*, apeil*, apil*, maxair*, oplo, skotos*
followed: following me, following us, being followed, followed me, followed us, stalking me, stalker, chasing me, tailing me, με ακολουθ*, μας ακολουθ*, με κυνηγ*, μας κυνηγ*, με παρακολουθει, με παρακολουθουν, me akolouth*, me akoloud*, mas akolouth*, me kynig*, me kinig*
accident: accident, accidents, car crash, crashed into, had a crash, been in a crash, collision, collided, injured, ambulance, overturned, hit by a, ran off the road, ατυχημ*, τρακαρ*, συγκρουσ*, συγκρουστ*, τραυματ*, ασθενοφορ*, ανατραπ*, atyxim*, atixim*, atyxhm*, trakar*, sygkrous*
theft: stolen, steal, steals, stealing, stole, robbed, carjack*, someone took my car, someone took my van, someone took my truck, car is gone, car is missing, van is missing, vehicle is missing, vehicle is gone, broke into my, κλαπ*, κλεψ*, εκλεψ*, κλοπη*, μου πηραν το αυτοκινητο, μου πηραν το οχημα, klap*, kleps*, eklep*, klopi*
theft_except: can't be stolen, cant be stolen, cannot be stolen, can not be stolen, won't be stolen, wont be stolen, will not be stolen, never be stolen, never get stolen, from being stolen, from getting stolen, δεν θα κλαπ*, να μην κλαπ*, den tha klap*, na min klap*, na mhn klap*
abuse: fuck*, motherfuck*, cunt, bitch*, asshole, piece of shit, γαμω, γαμησου, γαμιεσαι, γαμηθ*, μαλακα*, πουτανα, καριολ*, malaka*, gamo, gamisou, gamiese, poutana
