#!/usr/bin/env Rscript
# 07. Fusion isoform usage analysis.
#
# The analysis is conditional on detection of the parent fusion. An absent
# parent is NOT interpreted as zero isoform usage. When a parent is detected,
# an unobserved child isoform is assigned usage zero.
#
# Usage:
#   Rscript 07.analyze_fusion_isoform_usage.R [project_root] [output_dir]

required <- c("data.table", "ggplot2", "scales", "svglite")
missing <- required[!vapply(required, requireNamespace, logical(1), quietly = TRUE)]
if (length(missing)) stop("Missing R packages: ", paste(missing, collapse = ", "))
suppressPackageStartupMessages({
  library(data.table)
  library(ggplot2)
  library(scales)
  library(svglite)
})

args <- commandArgs(trailingOnly = TRUE)
script_arg <- grep("^--file=", commandArgs(FALSE), value = TRUE)
script_path <- if (length(script_arg)) {
  normalizePath(sub("^--file=", "", script_arg[1]), winslash = "/", mustWork = FALSE)
} else NA_character_

candidates <- unique(c(
  if (length(args) >= 1) args[1] else character(),
  Sys.getenv("FUSION_PROJECT_ROOT", unset = ""),
  if (!is.na(script_path)) file.path(dirname(script_path), "..", "..") else character(),
  getwd(),
  "E:/0_厦门大学/实验室项目/Fusion_longread"
))
candidates <- candidates[!is.na(candidates) & nzchar(candidates)]
is_root <- function(x) file.exists(file.path(
  x, "analysis", "result", "01.standardized_fusion_keys",
  "01_high_confidence_isoform_sample_calls.tsv.gz"
))
hit <- candidates[vapply(candidates, is_root, logical(1))]
if (!length(hit)) {
  stop("Cannot locate project root. Pass the Fusion_longread directory as argument 1.")
}
root <- normalizePath(hit[1], winslash = "/", mustWork = TRUE)
step01 <- file.path(root, "analysis", "result", "01.standardized_fusion_keys")
out <- if (length(args) >= 2) args[2] else {
  file.path(root, "analysis", "result", "07.isoform_usage")
}
dir.create(out, recursive = TRUE, showWarnings = FALSE)

calls_file <- file.path(step01, "01_high_confidence_isoform_sample_calls.tsv.gz")
audit_file <- file.path(step01, "01_sample_inclusion_audit.tsv")
for (f in c(calls_file, audit_file)) if (!file.exists(f)) stop("Input not found: ", f)

# Analysis thresholds. These affect inferential testing, not descriptive tables.
min_parent_positive_per_cohort <- 5L
min_isoform_positive_samples <- 5L
min_isoform_support_reads <- 20L
top_heatmap_isoforms <- 30L
plot_point_cap_per_group <- 4000L

COL_NORMAL <- "#405A91"
COL_CANCER <- "#EF4B35"
COL_GENE_PAIR <- "#0072B2"
COL_BREAKPOINT <- "#E69F00"

theme_nature <- function(base_size = 10) {
  theme_classic(base_size = base_size, base_family = "Arial") +
    theme(
      axis.text = element_text(colour = "black"),
      axis.title = element_text(colour = "black"),
      axis.line = element_line(linewidth = 0.55),
      axis.ticks = element_line(linewidth = 0.45),
      strip.background = element_blank(),
      strip.text = element_text(face = "bold", colour = "black"),
      legend.title = element_blank(),
      legend.position = "top",
      panel.spacing = grid::unit(1.0, "lines"),
      plot.margin = margin(8, 12, 8, 8)
    )
}

save_plot <- function(plot, name, width, height) {
  ggsave(file.path(out, paste0(name, ".png")), plot, width = width, height = height,
         dpi = 600, bg = "white")
  ggsave(file.path(out, paste0(name, ".pdf")), plot, width = width, height = height,
         device = if (capabilities("cairo")) cairo_pdf else pdf, bg = "white")
  ggsave(file.path(out, paste0(name, ".svg")), plot, width = width, height = height,
         device = svglite, bg = "white")
}

sample_for_plot <- function(d, group_cols, cap = plot_point_cap_per_group) {
  set.seed(20260902)
  d[, if (.N <= cap) .SD else .SD[sample.int(.N, cap)], by = group_cols]
}

calls <- fread(calls_file, na.strings = c("", "NA"))
needed <- c("sample_id", "cohort", "cell_line", "cancer", "feature_id",
            "gene_pair_id", "breakpoint_id", "sample_support_reads")
missing_cols <- setdiff(needed, names(calls))
if (length(missing_cols)) stop("Missing columns in isoform calls: ", paste(missing_cols, collapse = ", "))

calls[, cohort := fifelse(tolower(cohort) == "cancer", "Cancer",
                          fifelse(tolower(cohort) == "normal", "Normal", NA_character_))]
calls <- calls[!is.na(cohort) & !is.na(feature_id) & nzchar(feature_id)]
calls[, sample_support_reads := suppressWarnings(as.numeric(sample_support_reads))]
calls[!is.finite(sample_support_reads) | sample_support_reads < 0, sample_support_reads := 0]
calls[, cancer := fifelse(cohort == "Normal", "Normal", as.character(cancer))]
calls[is.na(cancer) | !nzchar(cancer), cancer := "Unspecified"]

# Defensively collapse any duplicate sample-isoform rows.
iso_sample <- calls[, .(
  isoform_reads = sum(sample_support_reads, na.rm = TRUE),
  cohort = first(cohort),
  cancer = first(cancer),
  cell_line = first(cell_line)
), by = .(sample_id, isoform_id = feature_id, gene_pair_id, breakpoint_id)]

make_usage <- function(parent_col, parent_level) {
  z <- copy(iso_sample)
  setnames(z, parent_col, "parent_id")
  z <- z[!is.na(parent_id) & nzchar(parent_id)]
  z[, parent_total_reads := sum(isoform_reads), by = .(sample_id, parent_id)]
  z[, parent_isoform_n := uniqueN(isoform_id), by = .(sample_id, parent_id)]
  z[, usage := fifelse(parent_total_reads > 0, isoform_reads / parent_total_reads, NA_real_)]
  z[, parent_level := parent_level]
  z[]
}

usage <- rbindlist(list(
  make_usage("gene_pair_id", "Gene pair"),
  make_usage("breakpoint_id", "Breakpoint")
), use.names = TRUE, fill = TRUE)

# One row per detected parent per sample: dominance and diversity.
parent_sample <- usage[, {
  p <- usage[is.finite(usage) & usage > 0]
  entropy <- if (length(p)) -sum(p * log(p)) else NA_real_
  .(
    parent_total_reads = first(parent_total_reads),
    observed_isoform_n = uniqueN(isoform_id),
    dominant_isoform_usage = if (length(p)) max(p) else NA_real_,
    shannon_entropy = entropy,
    effective_isoform_n = if (is.finite(entropy)) exp(entropy) else NA_real_
  )
}, by = .(sample_id, cohort, cancer, cell_line, parent_level, parent_id)]

# Cohort-wide parent complexity (number of distinct HC isoforms assigned to parent).
parent_complexity <- usage[, .(
  high_confidence_isoform_n = uniqueN(isoform_id),
  supporting_sample_n = uniqueN(sample_id),
  supporting_cancer_sample_n = uniqueN(sample_id[cohort == "Cancer"]),
  supporting_normal_sample_n = uniqueN(sample_id[cohort == "Normal"]),
  summed_isoform_support_reads = sum(isoform_reads)
), by = .(parent_level, parent_id)]

fwrite(usage, file.path(out, "07_isoform_usage_long.tsv.gz"), sep = "\t", na = "NA")
fwrite(parent_sample, file.path(out, "07_parent_sample_usage_summary.tsv.gz"), sep = "\t", na = "NA")
fwrite(parent_complexity, file.path(out, "07_parent_isoform_complexity.tsv"), sep = "\t", na = "NA")

# Cancer-type summaries are conditional on parent detection. Missing child
# isoforms within a detected parent are zero; missing parents are excluded.
summarise_by_group <- function(level_usage, group_var) {
  parent_samples <- unique(level_usage[, .(
    sample_id, parent_id, cohort, cancer, parent_total_reads
  )])
  isoforms <- unique(level_usage[, .(parent_id, isoform_id)])
  expanded <- merge(parent_samples, isoforms, by = "parent_id", allow.cartesian = TRUE)
  observed <- level_usage[, .(sample_id, parent_id, isoform_id, isoform_reads)]
  expanded <- observed[expanded, on = .(sample_id, parent_id, isoform_id)]
  expanded[is.na(isoform_reads), isoform_reads := 0]
  expanded[, usage := isoform_reads / parent_total_reads]
  expanded[, .(
    parent_positive_sample_n = uniqueN(sample_id),
    isoform_positive_sample_n = uniqueN(sample_id[isoform_reads > 0]),
    mean_usage = mean(usage),
    median_usage = median(usage),
    total_isoform_reads = sum(isoform_reads),
    total_parent_reads = sum(parent_total_reads)
  ), by = c("parent_id", "isoform_id", group_var)]
}

cancer_type_usage <- rbindlist(lapply(c("Gene pair", "Breakpoint"), function(lev) {
  z <- usage[parent_level == lev & cohort == "Cancer" & cancer != "Unspecified"]
  if (!nrow(z)) return(NULL)
  ans <- summarise_by_group(z, "cancer")
  ans[, parent_level := lev]
  ans
}), fill = TRUE)
fwrite(cancer_type_usage, file.path(out, "07_cancer_type_isoform_usage_summary.tsv.gz"),
       sep = "\t", na = "NA")

# Exploratory differential usage: quasibinomial model of child reads versus
# other parent reads among parent-positive samples. This handles overdispersion,
# but is not a substitute for a study-stratified model when metadata permit it.
fit_level <- function(level_usage) {
  lev <- unique(level_usage$parent_level)
  parent_samples <- unique(level_usage[, .(
    sample_id, parent_id, cohort, parent_total_reads
  )])
  parent_ok <- parent_samples[, .(n = uniqueN(sample_id)), by = .(parent_id, cohort)]
  parent_ok <- dcast(parent_ok, parent_id ~ cohort, value.var = "n", fill = 0)
  if (!"Cancer" %in% names(parent_ok)) parent_ok[, Cancer := 0L]
  if (!"Normal" %in% names(parent_ok)) parent_ok[, Normal := 0L]
  parent_ok <- parent_ok[
    Cancer >= min_parent_positive_per_cohort & Normal >= min_parent_positive_per_cohort,
    parent_id
  ]
  candidates <- level_usage[parent_id %in% parent_ok, .(
    positive_sample_n = uniqueN(sample_id[isoform_reads > 0]),
    total_isoform_reads = sum(isoform_reads)
  ), by = .(parent_id, isoform_id)]
  candidates <- candidates[
    positive_sample_n >= min_isoform_positive_samples &
      total_isoform_reads >= min_isoform_support_reads
  ]
  if (!nrow(candidates)) return(data.table())

  results <- vector("list", nrow(candidates))
  for (i in seq_len(nrow(candidates))) {
    pid <- candidates$parent_id[i]
    iid <- candidates$isoform_id[i]
    d <- parent_samples[parent_id == pid]
    obs <- level_usage[parent_id == pid & isoform_id == iid,
                       .(sample_id, isoform_reads)]
    d <- obs[d, on = "sample_id"]
    d[is.na(isoform_reads), isoform_reads := 0]
    d[, other_reads := pmax(parent_total_reads - isoform_reads, 0)]
    d[, cohort := factor(cohort, levels = c("Normal", "Cancer"))]
    fit <- tryCatch(
      suppressWarnings(glm(cbind(isoform_reads, other_reads) ~ cohort,
                           family = quasibinomial(), data = d)),
      error = function(e) NULL
    )
    if (is.null(fit) || !"cohortCancer" %in% rownames(coef(summary(fit)))) next
    cf <- coef(summary(fit))["cohortCancer", ]
    beta <- unname(cf["Estimate"])
    se <- unname(cf["Std. Error"])
    p <- unname(cf[grep("Pr\\(", names(cf), value = TRUE)[1]])
    results[[i]] <- data.table(
      parent_level = lev, parent_id = pid, isoform_id = iid,
      normal_parent_positive_n = d[cohort == "Normal", uniqueN(sample_id)],
      cancer_parent_positive_n = d[cohort == "Cancer", uniqueN(sample_id)],
      normal_isoform_positive_n = d[cohort == "Normal" & isoform_reads > 0, uniqueN(sample_id)],
      cancer_isoform_positive_n = d[cohort == "Cancer" & isoform_reads > 0, uniqueN(sample_id)],
      normal_mean_usage = d[cohort == "Normal", mean(isoform_reads / parent_total_reads)],
      cancer_mean_usage = d[cohort == "Cancer", mean(isoform_reads / parent_total_reads)],
      log_odds_ratio = beta,
      odds_ratio = exp(beta),
      conf_low = exp(beta - 1.96 * se),
      conf_high = exp(beta + 1.96 * se),
      p_value = p
    )
    if (i %% 250L == 0L) message(lev, " differential usage: ", i, "/", nrow(candidates))
  }
  ans <- rbindlist(results, fill = TRUE)
  if (nrow(ans)) ans[, fdr := p.adjust(p_value, method = "BH")]
  ans
}

differential <- rbindlist(lapply(c("Gene pair", "Breakpoint"), function(lev) {
  fit_level(usage[parent_level == lev])
}), fill = TRUE)
fwrite(differential, file.path(out, "07_cancer_normal_differential_isoform_usage.tsv"),
       sep = "\t", na = "NA")

# Plot A: number of isoforms per parent.
complexity_plot <- parent_complexity[high_confidence_isoform_n <=
  quantile(high_confidence_isoform_n, 0.995, na.rm = TRUE)]
p_a <- ggplot(complexity_plot,
              aes(parent_level, high_confidence_isoform_n, fill = parent_level,
                  colour = parent_level)) +
  geom_violin(width = 0.82, alpha = 0.30, linewidth = 0.65, trim = FALSE) +
  geom_boxplot(width = 0.20, outlier.shape = NA, fill = "white", linewidth = 0.55) +
  scale_fill_manual(values = c("Gene pair" = COL_GENE_PAIR, "Breakpoint" = COL_BREAKPOINT)) +
  scale_colour_manual(values = c("Gene pair" = COL_GENE_PAIR, "Breakpoint" = COL_BREAKPOINT)) +
  scale_y_continuous(breaks = pretty_breaks(5), expand = expansion(mult = c(0.01, 0.06))) +
  labs(x = NULL, y = "High-confidence isoforms per parent") +
  theme_nature() + theme(legend.position = "none")
save_plot(p_a, "07A_isoforms_per_parent", 4.4, 4.6)

# Plots B/C: parent-sample usage characteristics.
plot_parent_sample <- sample_for_plot(parent_sample[is.finite(dominant_isoform_usage)],
                                      c("parent_level", "cohort"))
plot_parent_sample[, cohort := factor(cohort, levels = c("Normal", "Cancer"))]
p_b <- ggplot(plot_parent_sample,
              aes(cohort, dominant_isoform_usage, fill = cohort, colour = cohort)) +
  geom_violin(width = 0.82, alpha = 0.28, linewidth = 0.60, trim = TRUE) +
  geom_boxplot(width = 0.18, outlier.shape = NA, fill = "white", linewidth = 0.5) +
  scale_fill_manual(values = c("Normal" = COL_NORMAL, "Cancer" = COL_CANCER)) +
  scale_colour_manual(values = c("Normal" = COL_NORMAL, "Cancer" = COL_CANCER)) +
  scale_y_continuous(labels = label_percent(accuracy = 1), limits = c(0, 1.02),
                     expand = expansion(mult = c(0, 0.02))) +
  facet_wrap(~parent_level, nrow = 1) +
  labs(x = NULL, y = "Dominant isoform usage") +
  theme_nature() + theme(legend.position = "none")
save_plot(p_b, "07B_dominant_isoform_usage", 7.0, 4.4)

p_c <- ggplot(plot_parent_sample,
              aes(cohort, effective_isoform_n, fill = cohort, colour = cohort)) +
  geom_violin(width = 0.82, alpha = 0.28, linewidth = 0.60, trim = TRUE) +
  geom_boxplot(width = 0.18, outlier.shape = NA, fill = "white", linewidth = 0.5) +
  scale_fill_manual(values = c("Normal" = COL_NORMAL, "Cancer" = COL_CANCER)) +
  scale_colour_manual(values = c("Normal" = COL_NORMAL, "Cancer" = COL_CANCER)) +
  scale_y_continuous(breaks = pretty_breaks(5), expand = expansion(mult = c(0.01, 0.06))) +
  facet_wrap(~parent_level, nrow = 1, scales = "free_y") +
  labs(x = NULL, y = "Effective number of isoforms") +
  theme_nature() + theme(legend.position = "none")
save_plot(p_c, "07C_isoform_usage_diversity", 7.0, 4.4)

# Plot D: cancer-type usage of recurrent breakpoint-level isoforms. Ranking
# favours broad cancer-type coverage and variability, not raw read abundance.
heat <- cancer_type_usage[parent_level == "Breakpoint" & parent_positive_sample_n >= 2]
if (nrow(heat)) {
  ranking <- heat[, .(
    cancer_type_n = uniqueN(cancer),
    usage_range = max(mean_usage) - min(mean_usage),
    positive_samples = sum(isoform_positive_sample_n)
  ), by = isoform_id][order(-cancer_type_n, -usage_range, -positive_samples)]
  keep <- head(ranking$isoform_id, top_heatmap_isoforms)
  cancer_order <- heat[isoform_id %in% keep,
                       .(detected = sum(isoform_positive_sample_n)), by = cancer][order(-detected)]$cancer
  heat <- heat[isoform_id %in% keep]
  heat[, isoform_label := factor(isoform_id, levels = rev(keep))]
  heat[, cancer := factor(cancer, levels = cancer_order)]
  p_d <- ggplot(heat, aes(cancer, isoform_label, fill = mean_usage)) +
    geom_tile(colour = "white", linewidth = 0.25) +
    scale_fill_gradientn(colours = c("#F7FBFF", "#6BAED6", "#2171B5", "#08306B"),
                         limits = c(0, 1), labels = label_percent(accuracy = 1),
                         na.value = "white") +
    labs(x = "Cancer type", y = "Breakpoint-level fusion isoform",
         fill = "Mean usage") +
    theme_nature(8) +
    theme(axis.text.x = element_text(angle = 45, hjust = 1),
          axis.text.y = element_blank(), axis.ticks.y = element_blank(),
          legend.position = "right", legend.title = element_text(size = 8))
  save_plot(p_d, "07D_cancer_type_isoform_usage", 8.2, 6.0)
}

# Plot E: exploratory Cancer-versus-Normal differential usage.
if (nrow(differential)) {
  differential[, direction := fifelse(
    fdr < 0.05 & odds_ratio > 1, "Cancer-enriched",
    fifelse(fdr < 0.05 & odds_ratio < 1, "Normal-enriched", "Not significant")
  )]
  differential[, log2_or_plot := pmax(pmin(log2(odds_ratio), 10), -10)]
  differential[, neglog10_fdr := -log10(pmax(fdr, .Machine$double.xmin))]
  p_e <- ggplot(differential,
                aes(log2_or_plot, neglog10_fdr, colour = direction)) +
    geom_hline(yintercept = -log10(0.05), linetype = 2, colour = "#777777", linewidth = 0.45) +
    geom_vline(xintercept = 0, linetype = 2, colour = "#777777", linewidth = 0.45) +
    geom_point(alpha = 0.55, size = 1.1) +
    scale_colour_manual(values = c(
      "Cancer-enriched" = COL_CANCER,
      "Normal-enriched" = COL_NORMAL,
      "Not significant" = "#B3B3B3"
    )) +
    facet_wrap(~parent_level, nrow = 1, scales = "free") +
    labs(x = expression(log[2]~"Cancer/Normal isoform-usage odds ratio"),
         y = expression(-log[10]~"BH-FDR")) +
    theme_nature()
  save_plot(p_e, "07E_cancer_normal_differential_isoform_usage", 7.4, 4.3)
}

audit <- data.table(
  metric = c(
    "project_root", "input_isoform_sample_rows", "unique_high_confidence_isoforms",
    "included_samples_with_isoforms", "gene_pair_parents", "breakpoint_parents",
    "usage_denominator", "absent_parent_handling", "absent_child_with_detected_parent_handling",
    "differential_model", "minimum_parent_positive_samples_per_cohort",
    "minimum_isoform_positive_samples", "minimum_isoform_support_reads",
    "differential_tests", "primary_isoform_definition"
  ),
  value = c(
    root, nrow(iso_sample), uniqueN(iso_sample$isoform_id), uniqueN(iso_sample$sample_id),
    parent_complexity[parent_level == "Gene pair", .N],
    parent_complexity[parent_level == "Breakpoint", .N],
    "sum of high-confidence child-isoform supporting reads within sample and parent",
    "excluded from conditional usage analysis", "usage set to zero",
    "quasibinomial child reads versus other parent reads; exploratory unstratified Cancer/Normal comparison",
    min_parent_positive_per_cohort, min_isoform_positive_samples, min_isoform_support_reads,
    nrow(differential),
    "01 internal exact plus internal fuzzy <=5 bp representative-coordinate clustering"
  )
)
fwrite(audit, file.path(out, "07_analysis_audit.tsv"), sep = "\t", na = "NA")

message("Completed: ", normalizePath(out, winslash = "/", mustWork = TRUE))
message("HC isoforms: ", format(uniqueN(iso_sample$isoform_id), big.mark = ","))
message("Gene-pair parents: ", format(parent_complexity[parent_level == "Gene pair", .N], big.mark = ","))
message("Breakpoint parents: ", format(parent_complexity[parent_level == "Breakpoint", .N], big.mark = ","))
message("Differential usage tests: ", format(nrow(differential), big.mark = ","))
