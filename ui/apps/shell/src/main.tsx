import { createRoot } from "react-dom/client";
import { App } from "./App";
import { Follow } from "./Follow";
import "./theme.css";

const follow = new URLSearchParams(location.search).has("follow");
createRoot(document.getElementById("root")!).render(follow ? <Follow /> : <App />);
