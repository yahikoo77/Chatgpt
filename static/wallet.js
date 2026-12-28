// Lokale Ansichtsdaten. Die Kartenkennung bleibt über alle Sammelrunden gleich.
export function walletCard(restaurant, card) {
  return {
    restaurant: restaurant.slug,
    name: restaurant.name,
    logo: "/static/" + restaurant.logo,
    color: restaurant.farbe,
    accent: restaurant.akzent,
    code: card.code,
    qr: "/api/card-qr/" + restaurant.slug,
    stamps: card.stamps,
    goal: card.goal,
    reward: card.reward,
    version: card.version
  };
}

// Lokale Zuordnung für spätere Aussteller. Keine Zugangsdaten oder Netzwerkaufrufe.
export function applePreview(card) {
  return {...card, serialNumber: card.code};
}

export function googlePreview(card) {
  return {...card, classSuffix: card.restaurant, objectSuffix: card.code};
}
