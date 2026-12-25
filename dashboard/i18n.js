export const texts = {
  fr: {
    now: "Maintenant", next: "3 prochaines heures", past: "Mesures",
    humidity: "Humidité", pressure: "Pression", trend: "Tendance sur 3 h", light: "Luminosité",
    temperature: "Température", quantity: "Grandeur affichée", range: "Période", day: "24 h", week: "7 jours",
    temperatureUnit: "Température (°C)", humidityUnit: "Humidité (%)", pressureUnit: "Pression (hPa)",
    measured: "Mesuré", ours: "Notre modèle", simulated: "Données simulées",
    online: "En ligne", offline: "Hors ligne", stale: "Données anciennes", unknown: "État inconnu",
    raining: "Capteur de pluie mouillé", dry: "Pas de pluie",
    updated: (age) => `Mesuré ${age}`,
    staleBanner: (age) => `Pas de nouvelle mesure : la dernière a été reçue ${age}.`,
    lost: "Le serveur ne répond pas. Nouvel essai automatique.",
    empty: "Aucune mesure reçue pour le moment.",
    needHistory: "La prévision a besoin des 24 dernières heures de mesures, sans trou.",
    needFresh: "Prévision en pause : elle reprendra avec la prochaine mesure.",
    modelNote: "Notre modèle est entraîné sur des données météo ERA5, pas encore sur les mesures de la station.",
    wet: (h) => `Capteur de pluie mouillé (${h} sur la période)`,
    noWet: "Capteur de pluie mouillé (jamais sur la période)",
    table: "Voir les valeurs heure par heure", hour: "Heure", rain: "Pluie", yes: "Oui", no: "Non",
    chart: (name, lo, hi) => `${name}, de ${lo} à ${hi}. Flèches gauche et droite pour lire les valeurs.`,
    credit: "Prévision publique :", authors: "Station par Aya Laajoul. Données, prévision et dashboard par Kaoutar.",
    actual: "Ce qui s'est passé",
    replayTitle: "Démo : une vraie semaine rejouée",
    replayNote: "Données météo ERA5, pas les mesures de notre station. À chaque heure, notre modèle ne connaît que le passé.",
    replayPast: "Météo (ERA5)", replayMeasured: "Passé (ERA5)",
    play: "Lecture", pause: "Pause", moment: "Moment de la semaine", replay: "Démo",
    rainFell: "Pluie", replayNoRain: "Pas de pluie",
    replayWet: (h) => `Pluie (${h} sur la période)`, replayNoWet: "Pluie (aucune sur la période)",
    replayModelNote: "Notre modèle a été entraîné sur les années 2022 à 2025 : il n'a jamais vu cette semaine.",
    weekErrors: (ours, said) => `Erreur moyenne à +3 h sur cette semaine : notre modèle ${ours}, Open-Meteo ${said}.`,
    alerts: "Alertes des dernières 24 h",
    alertTypes: { rain_now: "Il pleut sur la station", rain_forecast: "Pluie prévue par la station", sensor_fault: "Un capteur ne répond plus" },
    risk: (p) => ` (risque : ${p} %)`,
    other: "English", unavailable: "indisponible",
  },
  en: {
    now: "Now", next: "Next 3 hours", past: "Measurements",
    humidity: "Humidity", pressure: "Pressure", trend: "3 h trend", light: "Light",
    temperature: "Temperature", quantity: "Quantity shown", range: "Period", day: "24 h", week: "7 days",
    temperatureUnit: "Temperature (°C)", humidityUnit: "Humidity (%)", pressureUnit: "Pressure (hPa)",
    measured: "Measured", ours: "Our model", simulated: "Simulated data",
    online: "Online", offline: "Offline", stale: "Old data", unknown: "Status unknown",
    raining: "Rain sensor is wet", dry: "No rain",
    updated: (age) => `Measured ${age}`,
    staleBanner: (age) => `No new reading: the last one arrived ${age}.`,
    lost: "The server isn't answering. Retrying automatically.",
    empty: "No readings yet.",
    needHistory: "The forecast needs the last 24 hours of readings, without a gap.",
    needFresh: "Forecast paused: it resumes with the next reading.",
    modelNote: "Our model is trained on ERA5 weather data, not yet on the station's own readings.",
    wet: (h) => `Rain sensor wet (${h} over the period)`,
    noWet: "Rain sensor wet (never over the period)",
    table: "Show the values hour by hour", hour: "Hour", rain: "Rain", yes: "Yes", no: "No",
    chart: (name, lo, hi) => `${name}, from ${lo} to ${hi}. Left and right arrows read the values.`,
    credit: "Public forecast:", authors: "Station by Aya Laajoul. Data, forecast and dashboard by Kaoutar.",
    actual: "What happened",
    replayTitle: "Demo: a real week, replayed",
    replayNote: "ERA5 weather data, not our station's readings. At every hour, our model only knows the past.",
    replayPast: "Weather (ERA5)", replayMeasured: "Past (ERA5)",
    play: "Play", pause: "Pause", moment: "Moment of the week", replay: "Demo",
    rainFell: "Rain", replayNoRain: "No rain",
    replayWet: (h) => `Rain (${h} over the period)`, replayNoWet: "Rain (none over the period)",
    replayModelNote: "Our model was trained on the years 2022 to 2025: it has never seen this week.",
    weekErrors: (ours, said) => `Average error at +3 h over this week: our model ${ours}, Open-Meteo ${said}.`,
    alerts: "Alerts, last 24 h",
    alertTypes: { rain_now: "Raining at the station", rain_forecast: "Rain predicted by the station", sensor_fault: "A sensor stopped answering" },
    risk: (p) => ` (risk: ${p}%)`,
    other: "Français", unavailable: "unavailable",
  },
};

// "il y a 2 min", "3 hours ago"
export function ago(seconds, lang) {
  const f = new Intl.RelativeTimeFormat(lang, { numeric: "always", style: "short" });
  if (seconds < 90) return f.format(-Math.max(0, Math.round(seconds)), "second");
  if (seconds < 5400) return f.format(-Math.round(seconds / 60), "minute");
  if (seconds < 129600) return f.format(-Math.round(seconds / 3600), "hour");
  return f.format(-Math.round(seconds / 86400), "day");
}

export function duration(seconds) {
  const minutes = Math.round(seconds / 60);
  if (minutes < 60) return `${minutes} min`;
  const rest = minutes % 60;
  return `${Math.floor(minutes / 60)} h${rest ? ` ${String(rest).padStart(2, "0")}` : ""}`;
}
