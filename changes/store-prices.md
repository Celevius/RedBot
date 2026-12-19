### Added
- **Prices from more stores**: board cards and Blackboard notes compare Steam, GOG and the Microsoft Store and show
  the best price in € and £ with a link to the store (`💶 Best price: -35% 19,49€ · £16.24 at GOG · Steam 29,99€`).
  No API key needed. Games that aren't on Steam get GOG / Microsoft Store prices too.
- **💶 All prices (N)** button: a private list of every store with its price, the old price during a sale and a
  link. Battle.net shows there as a link without a price (no public price source).
- `/redbot prices store-link game store [url] [hide]`: set the right store page for a game (e.g. another edition)
  or hide a store for it.

### Changed
- The board shows a game's price all the time, not only during a Steam sale. The sale badge on the picture names the
  cheapest store (e.g. **-35% at GOG**); the separate "-50% on Steam" button is replaced by the store link in the
  price line and **All prices**.
