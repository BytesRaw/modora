// SPDX-License-Identifier: Apache-2.0
import { t } from "@modora/i18n";
/** The emoji offered for reactions and messages; any other can be typed or pasted. */

export const QUICK = ["👍", "❤️", "😂", "🎉", "👀", "✅"];

export const EMOJI: [string, string][] = [
  ["👍", "thumbs up yes ok"], ["👎", t("thumbs down no")], ["👌", "ok perfect"], ["👏", "applause bravo"], ["🙏", "thanks please"], ["🙌", "hooray hands"],
  ["💪", "strong"], ["🤝", "handshake deal agreed"], ["👋", "hello bye wave"], ["🤞", "fingers crossed luck"], ["☝️", "point up"], ["🫡", "salute yes"],
  ["😀", "grin happy"], ["😄", "smile happy"], ["😂", "laugh tears"], ["🙂", "smile"], ["😉", "wink"], ["😊", "blush happy"],
  ["😍", "love eyes"], ["😎", "cool sunglasses"], ["🤔", "think hmm"], ["😅", "sweat relief"], ["😬", "grimace awkward"], ["🙄", "eye roll"],
  ["😴", "sleep tired"], ["😢", "sad cry"], ["😭", "cry loud"], ["😡", "angry"], ["🤯", "mind blown"], ["😱", "scream fear"],
  ["🤷", "shrug dunno"], ["🤦", "facepalm"], ["🥳", "party"], ["🤒", "sick ill"], ["❤️", "heart love"], ["💔", "broken heart"],
  ["🎉", "party celebrate"], ["🎂", "birthday cake"], ["🏆", "trophy win"], ["🔥", "fire hot"], ["⭐", "star"], ["✨", "sparkles new"],
  ["💡", "idea light"], ["🚀", "rocket launch"], ["👀", "eyes look"], ["✅", "done check yes"], ["❌", t("no cross wrong")], ["⚠️", "warning"],
  ["❓", "question"], ["❗", "important"], ["💯", "hundred"], ["⏰", "clock late"], ["⏳", "wait hourglass"], ["📅", "calendar date"],
  ["📌", "pin"], ["📎", "attachment clip"], ["📄", "document"], ["📦", "package delivery"], ["🚚", "truck delivery"], ["🛠️", "tools fix"],
  ["🐛", "bug"], ["💰", "money"], ["📈", "chart up growth"], ["📉", "chart down"], ["📞", "phone call"], ["✉️", "mail letter"],
  ["☕", "coffee break"], ["🍕", "pizza lunch"], ["🍻", "beer drinks"], ["🌴", "holiday palm"], ["🏠", "home office"], ["🌧️", "rain"],
];
