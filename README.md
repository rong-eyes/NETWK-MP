# CSNETWK MP 7WD

**Build & Run**

Link to the repo: https://github.com/rong-eyes/NETWK-MP?fbclid=IwY2xjawV7d9hleHRuA2FlbQIxMQBwZG9mBHNydGMGYXBwX2lkATAAAR8lI58yJ8daVkphz6Eksu4hIgobOLBVfGJ4pTHu5b_--fRuGBp1cO27_tOZsw_aem_XiWzV7kLoHc0lmizT8frQQ

The project requires Python 3.9 or higher and relies exclusively on Python’s built-in standard libraries and other open source libraries. Before launching the application, verify that main.py is located in the same working directory as the static rulebook files (cards.json and wonders.json) and all supporting modules (constants.py, verbose.py, draft.py, game_logic.py, lobby.py, node.py, protocol.py, publiclog.py, scoring.py, seed.py, and trading.py). Ensure that the operating system firewall permits Python to send and receive UDP traffic on port 7777 for lobby discovery as well as ephemeral UDP ports for the gameplay. 

To launch a peer instance, open a terminal in the project’s root directory and run python3 main.py - - room <room code> - - name <display_name> -v (for example, python3 main.py - - room csnetwk - - name Marco -v), ensuring that 3 to 7 players join using the exact room code. If - - room is omitted, the terminal will prompt for the room code interactively at startup. To activate the verbose mode, it can be enabled at startup by passing the -v or - - verbose flag, or toggled dynamically at any point during the lobby or match by typing /verbose on, /verbose off, or /verbose into the console.

---
**Work Distribution**
| Task / Feature | Diego | Marco | Samira | Yreana |
| --- | --- | :---: | --- | --- |
| UDP socket handling, message framing, and per-peer channel management | |✅| |✅|
| Lobby Phase: presence gossip, roster convergence, session formation | |✅| | |
| Randomness Ceremony & Ring/Wonder/Guild derivation (commit-reveal) | | |✅️| |
| Draft Turn engine (commit-reveal, hand pass, all Ages and turns) | | | |✅️|
| Resource Trading logic |✅ | | | |
| Military Resolution & End-of-Game scoring consensus | |✅| | |
| Peer disconnection consensus & error handling |✅ | | | |
| Message serialisation/deserialisation (all message types) |✅ | | | |
| Verbose mode (message logging, toggle on/off) | | |✅️| |
| Testing & interoperability |✅|✅| |✅️|
| README / documentation / AI disclosure | | |✅|✅|

---
**AI Usage**

AI tools, specifically Gemini, Claude, and ChatGPT, were used to understand the flow of the program that was described in the RFC, as well as to assist in coding, especially when working with unfamiliar libraries such as sockets, threading, hashlib, etc. Additionally, these tools were used to help debug the code through generating test files and explaining through the chat window descriptions of errors.

---
**Limitations and Deviations From the RFC**

The RFC indicates a voluntary disclosure procedure for when a peer needs to prove which card is discarded or tucked in a dispute. This was not implemented as it was optional. 

