export const destinations = [
  {
    name: 'Kyoto', country: 'Japan', asset: 'kyoto',
    description: 'Temple gardens, tea traditions, and quiet autumn color.',
    overview: 'Kyoto rewards a visit built around its temple gardens, historic streets, and tea traditions. Leave time to explore one neighborhood on foot before crossing the city.',
    season: 'Spring and autumn',
    timing: 'Choose spring for cherry blossoms or autumn for changing leaves. Bloom and foliage timing varies, and both seasons draw crowds.',
    experiences: ['See the Golden Pavilion at Kinkaku-ji', 'Walk beneath the torii gates at Fushimi Inari', 'Spend time in a temple garden'],
    culture: 'Explore Uji tea, including matcha, or learn about the gestures and utensils used in a Japanese tea ceremony.',
    related: { caption: 'Torii gates at Fushimi Inari Shrine', url: 'https://unsplash.com/photos/torii-gates-at-fushimi-inari-shrine-aTl9dIWiltU' },
    sources: [
      ['Kyoto Travel · Seasonal gardens and major sights', 'https://kyoto.travel/en/travel-inspiration/kyoto-reservation-guide/'],
      ['Kyoto Travel · Uji tea', 'https://kyoto.travel/en/travel-inspiration/providing-hospitality-born-from-communication-between-people-through-uji-tea-kyoto-tourism-today/'],
    ],
  },
  {
    name: 'Swiss Alps', country: 'Switzerland', asset: 'alps',
    description: 'Timber chalets, mountain trails, and rail journeys.',
    overview: 'The Swiss Alps lend themselves to a trip centered on a mountain village. In Zermatt, the Matterhorn is the landmark around which walks, viewpoints, and winter sports are organized.',
    season: 'Summer for walking, winter for snow sports',
    timing: 'Plan around the activity you want most. Trail and lift access depends on local conditions and seasonal operations.',
    experiences: ['Hike around Zermatt in summer', 'Ride a mountain railway for views of the Matterhorn', 'Explore winter ski terrain near Zermatt'],
    culture: 'Swiss cheese traditions include fondue and raclette. In Valais, raclette is closely associated with the region’s Alpine food culture.',
    related: { caption: 'The Matterhorn in the Swiss Alps', url: 'https://unsplash.com/photos/matterhorn-in-europe-k25RyVyb0ng' },
    sources: [
      ['Switzerland Tourism · Zermatt', 'https://www.myswitzerland.com/en-us/destinations/zermatt/'],
      ['Switzerland Tourism · Swiss cuisine', 'https://www.myswitzerland.com/en-ca/planning/about-switzerland/custom-and-tradition/typical-food/'],
    ],
  },
  {
    name: 'Paris', country: 'France', asset: 'paris',
    description: 'Museum mornings, neighborhood markets, and café terraces.',
    overview: 'Paris is easy to explore through its neighborhoods. Use the Seine as a starting point, then make time for a museum, a market, and the streets between them.',
    season: 'Spring and autumn',
    timing: 'Spring suits garden visits and outdoor walks. Autumn pairs time in parks with museum visits on cooler, wetter days.',
    experiences: ['Walk along the Seine', 'Visit the Musée de l’Orangerie', 'Explore Canal Saint-Martin and its surrounding streets'],
    culture: 'Neighborhood food markets are places to discover seasonal produce and regional specialties. Leave time for a café or bistro meal between museums and walks.',
    related: { caption: 'Paris and the Seine', url: 'https://unsplash.com/photos/paris-france-cityscape-with-the-seine-river-lRJuL6ADBWI' },
    sources: [
      ['Paris je t’aime · Climate by season', 'https://parisjetaime.com/eng/article/climate-a098'],
      ['Paris je t’aime · Districts and museums', 'https://parisjetaime.com/eng/article/some-tips-for-getting-to-know-paris-better-a508'],
      ['Paris je t’aime · Food markets', 'https://parisjetaime.com/eng/article/food-and-specialist-markets-a366'],
    ],
  },
  {
    name: 'Ubud', country: 'Indonesia', asset: 'bali',
    description: 'Rice terraces, Balinese art, and temple traditions.',
    overview: 'In central Bali, Ubud brings rice-growing landscapes and Balinese artistic traditions close together. A visit can move between terraces outside town and cultural stops in the center.',
    season: 'April to October for outdoor plans',
    timing: 'Bali’s typically drier months are a good starting point for planning terrace walks. Local weather and growing cycles can still change what you see.',
    experiences: ['Walk among the Tegallalang rice terraces', 'Visit the Sacred Monkey Forest Sanctuary', 'Explore traditional Balinese dance and craft'],
    culture: 'Temple offerings and performing arts are part of Balinese life. Look for a traditional performance and make time to try Balinese dishes at a local warung.',
    related: { caption: 'Tegallalang rice terraces near Ubud', url: 'https://unsplash.com/photos/rice-terraces-jN9JnZ-SyVc' },
    sources: [
      ['Indonesia Travel · Ubud', 'https://www.indonesia.travel/gb/en/destination/bali-nusa-tenggara/bali/ubud'],
      ['Indonesia Travel · Bali seasons and activities', 'https://www.indonesia.travel/us/en/travel-ideas/culture/10-irresistible-things-about-bali'],
    ],
  },
  {
    name: 'Santorini', country: 'Greece', asset: 'santorini',
    description: 'Caldera villages, volcanic vineyards, and Aegean views.',
    overview: 'The caldera shapes how Santorini looks and how you move around it. Cliffside villages look across the water, while vineyards and archaeological sites tell a different part of the island’s story.',
    season: 'Spring and early autumn for walking',
    timing: 'Milder seasons are a good starting point for a walking-focused trip. Check local opening times and transport schedules when choosing dates.',
    experiences: ['Explore Oia and its caldera views', 'Visit the archaeological site at Akrotiri', 'Learn about basket-trained vines and Assyrtiko'],
    culture: 'Santorini fava is a local split-pea purée commonly paired with olive oil, onions, or capers. The island’s volcanic soils also shape its winemaking traditions.',
    related: { caption: 'Blue domes in Santorini', url: 'https://unsplash.com/photos/blue-domes-in-santorini-greece-aU5up8OPtWM' },
    sources: [
      ['Visit Greece · Caldera and Akrotiri', 'https://www.visitgreece.gr/en/routes/santorini-sunset-overlooking-the-caldera'],
      ['Visit Greece · Seasonal hiking guidance', 'https://www.visitgreece.gr/files/map/adventure.pdf#page=2'],
      ['Visit Greece · Santorini fava', 'https://www.visitgreece.gr/en/experiences/nature/architecture/santorini-fava-beans'],
      ['Visit Greece · Winemaking', 'https://www.visitgreece.gr/en/experiences/gastronomy/greek-wines/santorini-winemaking'],
    ],
  },
  {
    name: 'Marrakech', country: 'Morocco', asset: 'marrakech',
    description: 'Courtyard riads, medina lanes, and garden retreats.',
    overview: 'Marrakech moves between the activity of the medina and the stillness of its courtyards and gardens. Jemaa el-Fna offers a starting point for exploring the old city.',
    season: 'March to May or September to November',
    timing: 'Spring and autumn are generally more comfortable for walking than the hottest summer months.',
    experiences: ['Explore Jemaa el-Fna and the medina souks', 'Visit Majorelle Garden', 'See the grounds and architecture of El Badi Palace'],
    culture: 'Tanjia, a Marrakech specialty, is traditionally cooked in an earthenware jar. Around Jemaa el-Fna, food stalls share the square with musicians and storytellers.',
    related: { caption: 'A gathering in Jemaa el-Fna, Marrakech', url: 'https://unsplash.com/photos/a-large-crowd-of-people-in-a-city-square-HcW3qvCaYBc' },
    sources: [
      ['Visit Morocco · Marrakech and when to visit', 'https://www.visitmorocco.com/en/travel/marrakesh'],
      ['Visit Morocco · The medina', 'https://www.visitmorocco.com/en/travel/marrakech/medina'],
      ['Visit Morocco · Moroccan food and drink', 'https://www.visitmorocco.com/en/travel-info/food-drinks'],
    ],
  },
] as const

export type DestinationGuide = (typeof destinations)[number]

export function destinationLink(guide: DestinationGuide) {
  return `#destination/${guide.asset}` as const
}
