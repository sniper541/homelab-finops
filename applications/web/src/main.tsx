import React from "react";
import { createRoot } from "react-dom/client";
import App from "./App";
import "./fonts/manrope.css";
import "./styles.css";
import "./brand.css";
import "./welcome.css";
import "./glass.css";
import "./miniapp.css";

const root = createRoot(document.getElementById("root")!);
  root.render(<React.StrictMode><App /></React.StrictMode>);
