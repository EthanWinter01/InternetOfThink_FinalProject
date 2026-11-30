/* How the system works — also doubles as slide / video material. Numbers
 * here come from the team's own measurements in READMEMYFRIENDS.md. */
import { motion, useReducedMotion } from "framer-motion";
import { useTranslation } from "react-i18next";
import { Icon, Reveal } from "./components/bits";

const FLOW = [
  ["pir", "person", "node"],
  ["esp", "wave", "node"],
  ["pi", "scan", "pi"],
  ["db", "book", "db"],
  ["web", "light", "web"],
  ["human", "check", "human"],
  ["rpc", "book", "db"],
  ["gate", "gate", "node"],
];

const TOPIC_ROWS = [
  ["bookcheckin/node/light", "light"],
  ["bookcheckin/node/presence", "presence"],
  ["bookcheckin/gateway/thickness", "thickness"],
  ["bookcheckin/gateway/vibration", "vibration"],
  ["bookcheckin/vision/result", "vision"],
  ["bookcheckin/actuator/cmd", "actuator"],
];

export default function About() {
  const { t } = useTranslation();
  const reduce = useReducedMotion();

  return (
    <main className="page about">
      <Reveal className="page-head hero">
        <div>
          <span className="eyebrow">{t("about.eyebrow")}</span>
          <h1 className="display">{t("about.title")}</h1>
          <p className="lead">{t("about.lead")}</p>
        </div>
      </Reveal>

      <Reveal className="section">
        <h2 className="spine">{t("about.flowTitle")}</h2>
        <ol className="flow">
          {FLOW.map(([key, icon, lane], i) => (
            <motion.li
              key={key}
              className={`flow-step lane-${lane}`}
              initial={reduce ? false : { opacity: 0, y: 14 }}
              whileInView={{ opacity: 1, y: 0 }}
              viewport={{ once: true }}
              transition={{ delay: i * 0.07 }}
              whileHover={reduce ? undefined : { y: -4 }}
            >
              <span className="flow-n">{i + 1}</span>
              <Icon name={icon} size={22} />
              <span>{t(`about.flow.${key}`)}</span>
            </motion.li>
          ))}
        </ol>
      </Reveal>

      <Reveal className="section">
        <h2 className="spine">{t("about.whyTitle")}</h2>
        <div className="compare">
          <div className="compare-col good">
            <h3><Icon name="check" /> {t("about.qr")}</h3>
            <dl>
              <dt>{t("about.speed")}</dt><dd>{t("about.qrSpeed")}</dd>
              <dt>{t("about.accuracy")}</dt><dd>{t("about.qrAcc")}</dd>
              <dt>{t("about.failure")}</dt><dd>{t("about.qrFail")}</dd>
            </dl>
          </div>
          <div className="compare-col bad">
            <h3><Icon name="alert" /> {t("about.ocr")}</h3>
            <dl>
              <dt>{t("about.speed")}</dt><dd>{t("about.ocrSpeed")}</dd>
              <dt>{t("about.accuracy")}</dt><dd>{t("about.ocrAcc")}</dd>
              <dt>{t("about.failure")}</dt><dd>{t("about.ocrFail")}</dd>
            </dl>
          </div>
        </div>
        <div className="callout">
          <h3>{t("about.aiTitle")}</h3>
          <p>{t("about.aiBody")}</p>
        </div>
      </Reveal>

      <div className="two-col">
        <Reveal className="section">
          <h2 className="spine">{t("about.idTitle")}</h2>
          <div className="id-legend">
            <code className="id id-xl" dir="ltr">
              <span className="id-cu">CU-</span><span className="id-yy">69</span>{" "}
              <span className="id-cc">01</span> <span className="id-s">5</span> <span className="id-nnn">002</span>
            </code>
            <ul>
              <li><span className="swatch id-yy">YY</span> {t("about.idYY")}</li>
              <li><span className="swatch id-cc">CC</span> {t("about.idCC")}</li>
              <li><span className="swatch id-s">S</span> {t("about.idS")}</li>
              <li><span className="swatch id-nnn">NNN</span> {t("about.idNNN")}</li>
            </ul>
          </div>
        </Reveal>

        <Reveal className="section" delay={0.05}>
          <h2 className="spine">{t("about.topicsTitle")}</h2>
          <ul className="topics">
            {TOPIC_ROWS.map(([topic, key]) => (
              <li key={topic}>
                <code dir="ltr">{topic}</code>
                <span>{t(`about.topic.${key}`)}</span>
              </li>
            ))}
          </ul>
        </Reveal>
      </div>
    </main>
  );
}
