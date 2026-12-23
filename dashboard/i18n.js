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
    lost: "Le serveur ne répond pas. Nouvel essai automatique chaque minute.",
    empty: "Aucune mesure reçue pour le moment.",
    needHistory: "La prévision a besoin des 24 dernières heures de mesures, sans trou.",
    needFresh: "Prévision en pause : elle reprendra avec la prochaine mesure.",
    modelNote: "Notre modèle est entraîné sur des données météo ERA5, pas encore sur les mesures de la station.",
    wet: (h) => `Capteur de pluie mouillé (${h} sur la période)`,
    noWet: "Capteur de pluie mouillé (jamais sur la période)",
    table: "Voir les valeurs heure par heure", hour: "Heure", rain: "Pluie", yes: "Oui", no: "Non",
    chart: (name, lo, hi) => `${name}, de ${lo} à ${hi}. Flèches gauche et droite pour lire les valeurs.`,
    credit: "Prévision publique :", authors: "Station par Aya Laajoul. Données, prévision et dashboard par Kaoutar.",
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
    lost: "The server isn't answering. Retrying automatically every minute.",
    empty: "No readings yet.",
    needHistory: "The forecast needs the last 24 hours of readings, without a gap.",
    needFresh: "Forecast paused: it resumes with the next reading.",
    modelNote: "Our model is trained on ERA5 weather data, not yet on the station's own readings.",
    wet: (h) => `Rain sensor wet (${h} over the period)`,
    noWet: "Rain sensor wet (never over the period)",
    table: "Show the values hour by hour", hour: "Hour", rain: "Rain", yes: "Yes", no: "No",
    chart: (name, lo, hi) => `${name}, from ${lo} to ${hi}. Left and right arrows read the values.`,
    credit: "Public forecast:", authors: "Station by Aya Laajoul. Data, forecast and dashboard by Kaoutar.",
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
