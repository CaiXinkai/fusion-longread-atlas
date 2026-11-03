#!/usr/bin/env Rscript
# 02. Cancer-versus-Normal fusion burden after mapped-read normalisation.
# Inputs are produced by 01.build_standardized_fusion_keys.py.
# Usage:
#   Rscript 02.analyze_cancer_normal_fusion_burden.R [project_root] [output_dir]

required <- c("data.table", "ggplot2", "scales", "svglite", "MASS")
missing <- required[!vapply(required, requireNamespace, logical(1), quietly = TRUE)]
if (length(missing)) stop("Missing R packages: ", paste(missing, collapse = ", "))
suppressPackageStartupMessages({
  library(data.table); library(ggplot2); library(scales); library(svglite); library(MASS)
})

args <- commandArgs(trailingOnly = TRUE)
script_arg <- grep("^--file=", commandArgs(FALSE), value = TRUE)
script_path <- if (length(script_arg)) normalizePath(sub("^--file=", "", script_arg[1]), winslash = "/", mustWork = FALSE) else NA_character_
candidates <- unique(c(
  if (length(args) >= 1) args[1] else character(),
  Sys.getenv("FUSION_PROJECT_ROOT", unset = ""),
  if (!is.na(script_path)) file.path(dirname(script_path), "..", "..") else character(),
  getwd(), "E:/0_厦门大学/实验室项目/Fusion_longread"
))
candidates <- candidates[!is.na(candidates) & nzchar(candidates)]
is_root <- function(x) file.exists(file.path(x, "analysis", "result", "01.recommended_ctat_ffpm0_plus_hc3", "01_sample_inclusion_audit.tsv"))
hit <- candidates[vapply(candidates, is_root, logical(1))]
if (!length(hit)) stop("Cannot locate project root. Pass E:/0_厦门大学/实验室项目/Fusion_longread as argument 1")
root <- normalizePath(hit[1], winslash = "/", mustWork = TRUE)
step01 <- file.path(root, "analysis", "result", "01.recommended_ctat_ffpm0_plus_hc3")
out <- if (length(args) >= 2) args[2] else file.path(root, "analysis", "result", "02.cancer_normal_fusion_burden_ctat_ffpm0_plus_hc3")
dir.create(out, recursive = TRUE, showWarnings = FALSE)

theme_nature <- function(base_size = 10) {
  theme_classic(base_size = base_size, base_family = "Arial") +
    theme(
      axis.text = element_text(colour = "black"), axis.title = element_text(colour = "black"),
      axis.line = element_line(linewidth = 0.55), axis.ticks = element_line(linewidth = 0.45),
      plot.title = element_text(face = "bold", size = base_size + 2, hjust = 0),
      plot.subtitle = element_text(colour = "#4D4D4D", size = base_size - 1),
      legend.position = "none", plot.margin = margin(8, 12, 8, 8)
    )
}

save_plot <- function(plot, name, width = 4.6, height = 4.8) {
  ggsave(file.path(out, paste0(name, ".png")), plot, width = width, height = height, dpi = 600, bg = "white")
  ggsave(file.path(out, paste0(name, ".pdf")), plot, width = width, height = height,
         device = if (capabilities("cairo")) cairo_pdf else pdf, bg = "white")
  ggsave(file.path(out, paste0(name, ".svg")), plot, width = width, height = height,
         device = svglite, bg = "white")
}

first_value <- function(lines, key) {
  pattern <- paste0("^\\s*", key, ":\\s*")
  value <- grep(pattern, lines, value = TRUE, perl = TRUE)
  if (!length(value)) return(NA_character_)
  trimws(sub(pattern, "", value[1], perl = TRUE))
}

# Parse legacy reports that used Chinese labels (which may be mojibake after an
# encoding conversion).  The mapping-rate line is structurally stable: it is
# the first simple percentage field in the result block, preceded by total and
# mapped read integer fields.  Restricting the fallback to adjacent simple
# numeric fields avoids confusing thread counts, dates, coverage, or BAM size.
legacy_alignment_values <- function(lines) {
  clean <- trimws(lines)
  # Some legacy files have a mojibake question mark instead of the original
  # Chinese colon.  Extracting the final token is therefore safer than relying
  # on an ASCII ':' delimiter.
  trailing_value <- function(x) {
    hit <- regmatches(x, regexpr("[0-9][0-9,]*(?:\\.[0-9]+)?%?\\s*$", x, perl = TRUE))
    if (!length(hit) || !nzchar(hit)) return(NA_character_)
    trimws(hit)
  }
  simple_integer <- function(x) {
    value <- trailing_value(x)
    !is.na(value) && grepl("^[0-9][0-9,]*$", value)
  }
  simple_percent <- function(x) {
    value <- trailing_value(x)
    !is.na(value) && grepl("^[0-9]+(?:\\.[0-9]+)?%$", value, perl = TRUE)
  }

  rate_idx <- which(vapply(clean, simple_percent, logical(1)))
  if (!length(rate_idx)) {
    return(list(total_reads = NA_real_, mapped_reads = NA_real_, mapping_rate = NA_real_))
  }

  for (idx in rate_idx) {
    previous <- seq.int(max(1L, idx - 4L), idx - 1L)
    integer_idx <- previous[vapply(clean[previous], simple_integer, logical(1))]
    if (length(integer_idx) >= 2L) {
      chosen <- tail(integer_idx, 2L)
      parse_number <- function(x) suppressWarnings(as.numeric(gsub("[,]", "", trailing_value(x))))
      return(list(
        total_reads = parse_number(clean[chosen[1L]]),
        mapped_reads = parse_number(clean[chosen[2L]]),
        mapping_rate = suppressWarnings(as.numeric(sub("%$", "", trailing_value(clean[idx]))))
      ))
    }
  }
  list(total_reads = NA_real_, mapped_reads = NA_real_, mapping_rate = NA_real_)
}

parse_report <- function(path, folder_cohort) {
  lines <- readLines(path, warn = FALSE, encoding = "UTF-8")
  sample <- first_value(lines, "sample_id")
  if (is.na(sample) || !nzchar(sample)) sample <- sub("_alignment_report\\.txt$", "", basename(path), ignore.case = TRUE)
  numeric_value <- function(key) suppressWarnings(as.numeric(gsub("[,%[:space:]]", "", first_value(lines, key))))
  total_reads <- numeric_value("total_reads")
  mapped_reads <- numeric_value("mapped_reads")
  mapping_rate <- numeric_value("mapping_rate")
  parser_format <- "english_keyed"

  if (!is.finite(total_reads) || !is.finite(mapped_reads) || !is.finite(mapping_rate)) {
    legacy <- legacy_alignment_values(lines)
    if (!is.finite(total_reads)) total_reads <- legacy$total_reads
    if (!is.finite(mapped_reads)) mapped_reads <- legacy$mapped_reads
    if (!is.finite(mapping_rate)) mapping_rate <- legacy$mapping_rate
    if (is.finite(mapped_reads)) parser_format <- "legacy_structural_fallback"
  }

  # Recalculate a missing rate from counts, but retain the reported rate when
  # available so the audit can expose discrepancies in upstream reports.
  if (!is.finite(mapping_rate) && is.finite(total_reads) && total_reads > 0 && is.finite(mapped_reads)) {
    mapping_rate <- 100 * mapped_reads / total_reads
    parser_format <- paste0(parser_format, "+calculated_rate")
  }
  data.table(
    sample_id = trimws(sample), report_cohort = folder_cohort,
    total_reads = total_reads, mapped_reads = mapped_reads,
    mapping_rate = mapping_rate, qc_status = first_value(lines, "qc_status"),
    parser_format = parser_format,
    report_path = normalizePath(path, winslash = "/", mustWork = FALSE)
  )
}

collect_reports <- function(folder, cohort) {
  paths <- list.files(folder, pattern = "_alignment_report\\.txt$", recursive = TRUE, full.names = TRUE, ignore.case = TRUE)
  if (!length(paths)) return(data.table())
  rbindlist(lapply(paths, parse_report, folder_cohort = cohort), fill = TRUE)
}

# The Step-01 audit is the denominator authority: only tagged samples with calls.
samples <- fread(file.path(step01, "01_sample_inclusion_audit.tsv"), na.strings = c("", "NA"))
samples[, sample_id := trimws(sample_id)]
samples <- samples[data_status == "available" & toupper(included_in_step01) == "TRUE",
                   .(sample_id, cohort, cell_line, cancer, project, platform)]
samples[, cohort := factor(cohort, levels = c("Normal", "Cancer"))]

metadata_file <- file.path(root, "analysis", "result", "00.sample_metadata", "00_sample_metadata.tsv")
if (!file.exists(metadata_file)) stop("Input not found: ", metadata_file, "\nRun script 00 first.")
reports <- fread(metadata_file, na.strings = c("", "NA"))[, .(
  sample_id = trimws(sample_id), report_cohort = cohort,
  total_reads = as.numeric(total_reads), mapped_reads = as.numeric(mapped_reads),
  mapping_rate = as.numeric(mapping_rate), qc_status = alignment_qc_status,
  parser_format = "00_canonical_metadata", report_path = alignment_report_path
)]
reports[, sample_id := trimws(sample_id)]

# Keep one report per sample; duplicate paths are explicitly audited.
duplicate_reports <- reports[, .N, by = sample_id][N > 1]
if (nrow(duplicate_reports)) fwrite(merge(duplicate_reports, reports, by = "sample_id"), file.path(out, "02_duplicate_bam_reports.tsv"), sep = "\t")
setorder(reports, sample_id, -mapped_reads)
reports <- reports[!duplicated(sample_id)]

resolve_step01 <- function(primary, legacy = NULL) {
  p <- file.path(step01, primary)
  if (file.exists(p)) return(p)
  if (!is.null(legacy)) {
    q <- file.path(step01, legacy)
    if (file.exists(q)) return(q)
  }
  stop("Input not found: ", p)
}

gene_pair_calls <- fread(resolve_step01("01_high_confidence_gene_pair_sample_calls.tsv.gz"), select = c("sample_id", "feature_id"))
breakpoint_calls <- fread(resolve_step01("01_high_confidence_breakpoint_sample_calls.tsv.gz",
                                         "01_high_confidence_event_sample_calls.tsv.gz"),
                          select = c("sample_id", "feature_id"))
iso_calls <- fread(file.path(step01, "01_high_confidence_isoform_sample_calls.tsv.gz"), select = c("sample_id", "feature_id"))
gene_pair_counts <- unique(gene_pair_calls[, .(sample_id = trimws(sample_id), feature_id)])[, .(gene_pair_count = .N), by = sample_id]
breakpoint_counts <- unique(breakpoint_calls[, .(sample_id = trimws(sample_id), feature_id)])[, .(breakpoint_count = .N), by = sample_id]
iso_counts <- unique(iso_calls[, .(sample_id = trimws(sample_id), feature_id)])[, .(isoform_count = .N), by = sample_id]

burden <- merge(samples, gene_pair_counts, by = "sample_id", all.x = TRUE)
burden <- merge(burden, breakpoint_counts, by = "sample_id", all.x = TRUE)
burden <- merge(burden, iso_counts, by = "sample_id", all.x = TRUE)
burden <- merge(burden, reports, by = "sample_id", all.x = TRUE)
burden[is.na(gene_pair_count), gene_pair_count := 0L]
burden[is.na(breakpoint_count), breakpoint_count := 0L]
burden[is.na(isoform_count), isoform_count := 0L]
burden[, report_file_present := !is.na(report_path) & nzchar(report_path)]
burden[, report_found := is.finite(mapped_reads) & mapped_reads > 0]
burden[, cohort_consistent := is.na(report_cohort) | as.character(cohort) == report_cohort]
burden[, gene_pairs_per_million_mapped := fifelse(report_found, gene_pair_count * 1e6 / mapped_reads, NA_real_)]
burden[, breakpoints_per_million_mapped := fifelse(report_found, breakpoint_count * 1e6 / mapped_reads, NA_real_)]
burden[, isoforms_per_million_mapped := fifelse(report_found, isoform_count * 1e6 / mapped_reads, NA_real_)]
fwrite(burden, file.path(out, "02_sample_fusion_burden.tsv"), sep = "\t", na = "NA")

missing_qc <- burden[report_found == FALSE,
                     .(sample_id, cohort, cell_line, cancer,
                       report_file_present, parser_format, report_path,
                       reason = fifelse(report_file_present,
                                        "report_present_but_unparseable",
                                        "report_file_not_found"))]
fwrite(missing_qc, file.path(out, "02_samples_without_usable_bam_report.tsv"), sep = "\t")

model_one <- function(count_col, rate_col, label) {
  d <- burden[report_found & cohort_consistent & is.finite(get(rate_col))]
  d[, cohort := relevel(factor(cohort), ref = "Normal")]
  formula_nb <- as.formula(paste0(count_col, " ~ cohort + offset(log(mapped_reads))"))
  fit <- tryCatch(MASS::glm.nb(formula_nb, data = d, control = glm.control(maxit = 100)), error = function(e) NULL)
  method <- "Negative-binomial count regression with log(mapped reads) offset"
  if (is.null(fit) || !"cohortCancer" %in% names(coef(fit))) {
    fit <- glm(formula_nb, data = d, family = quasipoisson(link = "log"))
    method <- "Quasi-Poisson count regression with log(mapped reads) offset"
  }
  estimate <- coef(summary(fit))["cohortCancer", "Estimate"]
  se <- coef(summary(fit))["cohortCancer", "Std. Error"]
  p_col <- grep("Pr\\(", colnames(coef(summary(fit))), value = TRUE)[1]
  p_model <- coef(summary(fit))["cohortCancer", p_col]
  wt <- wilcox.test(d[[rate_col]] ~ d$cohort, exact = FALSE)
  data.table(
    feature_level = label, normal_n = sum(d$cohort == "Normal"), cancer_n = sum(d$cohort == "Cancer"),
    normal_median_per_million = median(d[d$cohort == "Normal"][[rate_col]], na.rm = TRUE),
    cancer_median_per_million = median(d[d$cohort == "Cancer"][[rate_col]], na.rm = TRUE),
    cancer_normal_IRR = exp(estimate), IRR_CI_low = exp(estimate - 1.96 * se),
    IRR_CI_high = exp(estimate + 1.96 * se), model_p_value = p_model,
    wilcoxon_p_value = wt$p.value, model_method = method
  )
}

statistics <- rbindlist(list(
  model_one("gene_pair_count", "gene_pairs_per_million_mapped", "Gene pair"),
  model_one("breakpoint_count", "breakpoints_per_million_mapped", "Breakpoint"),
  model_one("isoform_count", "isoforms_per_million_mapped", "Isoform")
))
statistics[, model_FDR := p.adjust(model_p_value, method = "BH")]
statistics[, wilcoxon_FDR := p.adjust(wilcoxon_p_value, method = "BH")]
fwrite(statistics, file.path(out, "02_cancer_normal_burden_statistics.tsv"), sep = "\t")

plot_one <- function(rate_col, title, y_label, result_row, output_name) {
  d <- burden[report_found & cohort_consistent & is.finite(get(rate_col))]
  annotation <- sprintf("Depth-adjusted IRR = %.2f (95%% CI %.2f–%.2f); FDR = %.3g",
                        result_row$cancer_normal_IRR, result_row$IRR_CI_low,
                        result_row$IRR_CI_high, result_row$model_FDR)
  p <- ggplot(d, aes(cohort, .data[[rate_col]], fill = cohort, colour = cohort)) +
    geom_violin(trim = TRUE, width = 0.86, alpha = 0.28, linewidth = 0.55) +
    geom_boxplot(width = 0.18, fill = "white", outlier.shape = NA, linewidth = 0.52) +
    geom_jitter(width = 0.10, height = 0, size = 1.15, alpha = 0.62) +
    scale_fill_manual(values = c("Normal" = "#3C5488", "Cancer" = "#E64B35")) +
    scale_colour_manual(values = c("Normal" = "#3C5488", "Cancer" = "#E64B35")) +
    scale_y_continuous(trans = pseudo_log_trans(base = 10, sigma = 1),
                       labels = label_number(scale_cut = cut_short_scale()),
                       expand = expansion(mult = c(0.02, 0.10))) +
    labs(x = NULL, y = y_label, title = title,
         subtitle = paste0(annotation, "\nNormalised by mapped reads; each point represents one sample")) +
    theme_nature()
  save_plot(p, output_name)
}

plot_one("gene_pairs_per_million_mapped", "High-confidence fusion gene-pair burden",
         "Gene pairs per million mapped reads", statistics[feature_level == "Gene pair"],
         "02A_gene_pair_burden_cancer_vs_normal")
plot_one("breakpoints_per_million_mapped", "High-confidence fusion breakpoint burden",
         "Breakpoints per million mapped reads", statistics[feature_level == "Breakpoint"],
         "02B_breakpoint_burden_cancer_vs_normal")
plot_one("isoforms_per_million_mapped", "High-confidence fusion isoform burden",
         "Isoforms per million mapped reads", statistics[feature_level == "Isoform"],
         "02C_isoform_burden_cancer_vs_normal")

# Cancer-type-specific analysis. Each cancer type uses the same eligible Normal
# samples as reference. Counts are modelled with mapped reads as an offset.
burden[, cancer_type_group := fifelse(
  as.character(cohort) == "Normal", "Normal", trimws(as.character(cancer))
)]
burden[cancer_type_group %chin% c("", "NA", "Unknown", "unknown") | is.na(cancer_type_group),
       cancer_type_group := "Cancer, unlabelled"]

# The `cancer` field of Normal samples records the cancer type(s) for which the
# tissue is an eligible reference, for example "LUAD;LUSC" or "LAML；LCML".
# Accept both ASCII and full-width separators so Chinese Excel punctuation does
# not silently remove an otherwise valid tissue-matched Normal reference.
matches_reference <- function(reference_field, cancer_type) {
  vapply(strsplit(as.character(reference_field), "[;；,，|/]+", perl = TRUE), function(x) {
    toupper(trimws(cancer_type)) %in% toupper(trimws(x))
  }, logical(1))
}

eligible_cancer_types <- sort(unique(burden[
  report_found & cohort_consistent & as.character(cohort) == "Cancer" &
    cancer_type_group != "Cancer, unlabelled", cancer_type_group
]))

# A violin distribution, quartiles, and a two-group count-regression contrast
# are not estimable when either side contains only one sample.
min_group_n_for_comparison <- 2L

reference_audit <- rbindlist(lapply(eligible_cancer_types, function(type_i) {
  normal_rows <- burden[
    report_found & cohort_consistent & as.character(cohort) == "Normal" &
      matches_reference(cancer, type_i),
    .(cancer_type = type_i, sample_id, normal_tissue = cell_line,
      reference_annotation = cancer, mapped_reads, mapping_rate)
  ]
  normal_rows
}), fill = TRUE)
fwrite(reference_audit, file.path(out, "02_cancer_type_normal_reference_samples.tsv"),
       sep = "\t", na = "NA")

comparison_audit <- rbindlist(lapply(eligible_cancer_types, function(type_i) {
  cancer_ids <- burden[report_found & cohort_consistent & as.character(cohort) == "Cancer" &
                         cancer_type_group == type_i, unique(sample_id)]
  normal_ids <- burden[report_found & cohort_consistent & as.character(cohort) == "Normal" &
                         matches_reference(cancer, type_i), unique(sample_id)]
  status <- if (!length(normal_ids)) {
    "no_matched_normal_reference"
  } else if (length(normal_ids) < min_group_n_for_comparison) {
    "insufficient_normal_n"
  } else if (length(cancer_ids) < min_group_n_for_comparison) {
    "insufficient_cancer_n"
  } else {
    "analysed"
  }
  data.table(cancer_type = type_i, cancer_n = length(cancer_ids), normal_reference_n = length(normal_ids),
             minimum_required_per_group = min_group_n_for_comparison,
             comparison_status = status)
}), fill = TRUE)
fwrite(comparison_audit, file.path(out, "02_cancer_type_comparison_audit.tsv"), sep = "\t")
analysable_cancer_types <- comparison_audit[comparison_status == "analysed", cancer_type]

fit_cancer_type <- function(count_col, rate_col, label) {
  cancer_types <- analysable_cancer_types
  ans <- rbindlist(lapply(cancer_types, function(type_i) {
    d_cancer <- copy(burden[
      report_found & cohort_consistent & is.finite(get(rate_col)) &
        as.character(cohort) == "Cancer" & cancer_type_group == type_i
    ])
    d_normal <- copy(burden[
      report_found & cohort_consistent & is.finite(get(rate_col)) &
        as.character(cohort) == "Normal" & matches_reference(cancer, type_i)
    ])
    d <- rbindlist(list(d_normal, d_cancer), fill = TRUE)
    d[, comparison_group := factor(
      fifelse(as.character(cohort) == "Normal", "Normal", "Cancer"),
      levels = c("Normal", "Cancer")
    )]
    if (!any(d$comparison_group == "Cancer") || !any(d$comparison_group == "Normal")) return(NULL)
    formula_i <- as.formula(paste0(count_col, " ~ comparison_group + offset(log(mapped_reads))"))
    fit <- tryCatch(MASS::glm.nb(formula_i, data = d, control = glm.control(maxit = 100)),
                    error = function(e) NULL)
    method <- "Negative-binomial count regression with log(mapped reads) offset"
    if (is.null(fit) || !"comparison_groupCancer" %in% names(coef(fit))) {
      fit <- tryCatch(glm(formula_i, data = d, family = quasipoisson(link = "log")),
                      error = function(e) NULL)
      method <- "Quasi-Poisson count regression with log(mapped reads) offset"
    }
    estimate <- se <- p_model <- NA_real_
    if (!is.null(fit) && "comparison_groupCancer" %in% rownames(coef(summary(fit)))) {
      tab <- coef(summary(fit))
      estimate <- tab["comparison_groupCancer", "Estimate"]
      se <- tab["comparison_groupCancer", "Std. Error"]
      p_col <- grep("Pr\\(", colnames(tab), value = TRUE)[1]
      if (length(p_col) && !is.na(p_col)) p_model <- tab["comparison_groupCancer", p_col]
    }
    data.table(
      feature_level = label, cancer_type = type_i,
      normal_n = sum(d$comparison_group == "Normal"),
      cancer_type_n = sum(d$comparison_group == "Cancer"),
      normal_median_per_million = median(d[comparison_group == "Normal"][[rate_col]], na.rm = TRUE),
      cancer_type_median_per_million = median(d[comparison_group == "Cancer"][[rate_col]], na.rm = TRUE),
      cancer_type_vs_normal_IRR = exp(estimate),
      IRR_CI_low = exp(estimate - 1.96 * se), IRR_CI_high = exp(estimate + 1.96 * se),
      model_p_value = p_model, model_method = method
    )
  }), fill = TRUE)
  ans[, model_FDR := p.adjust(model_p_value, method = "BH")]
  ans[]
}

cancer_type_statistics <- rbindlist(list(
  fit_cancer_type("gene_pair_count", "gene_pairs_per_million_mapped", "Gene pair"),
  fit_cancer_type("breakpoint_count", "breakpoints_per_million_mapped", "Breakpoint"),
  fit_cancer_type("isoform_count", "isoforms_per_million_mapped", "Isoform")
), fill = TRUE)
fwrite(cancer_type_statistics, file.path(out, "02_cancer_type_burden_statistics.tsv"),
       sep = "\t", na = "NA")

plot_cancer_types <- function(rate_col, feature_label, y_label, output_name) {
  pieces <- lapply(analysable_cancer_types, function(type_i) {
    dn <- copy(burden[
      report_found & cohort_consistent & is.finite(get(rate_col)) &
        as.character(cohort) == "Normal" & matches_reference(cancer, type_i)
    ])
    dc <- copy(burden[
      report_found & cohort_consistent & is.finite(get(rate_col)) &
        as.character(cohort) == "Cancer" & cancer_type_group == type_i
    ])
    if (!nrow(dn) || !nrow(dc)) return(NULL)
    dn[, display_group := "Normal"]
    dc[, display_group := "Cancer"]
    z <- rbindlist(list(dn, dc), fill = TRUE)
    z[, cancer_type_plot := type_i]
    z
  })
  d <- rbindlist(pieces, fill = TRUE)
  if (!nrow(d)) stop("No cancer type has both Cancer samples and tissue-matched Normal references")

  # Use one fixed alphabetical order at all three feature levels. Computing the
  # order from the burden at each level would make Gene pair, Breakpoint and
  # Isoform panels inconsistent and visually difficult to compare.
  type_order <- sort(unique(as.character(d$cancer_type_plot)))
  d[, cancer_type_plot := factor(cancer_type_plot, levels = type_order)]
  d[, display_group := factor(display_group, levels = c("Normal", "Cancer"))]

  sig <- copy(cancer_type_statistics[feature_level == feature_label & cancer_type %chin% type_order])
  sig[, cancer_type_plot := factor(cancer_type, levels = type_order)]
  sig[, x_numeric := as.numeric(cancer_type_plot)]
  sig[, significance := fifelse(is.na(model_FDR), "NA",
                         fifelse(model_FDR < 0.0001, "****",
                         fifelse(model_FDR < 0.001, "***",
                         fifelse(model_FDR < 0.01, "**",
                         fifelse(model_FDR < 0.05, "*", "ns")))))]
  ymax <- d[, .(group_max = max(get(rate_col), na.rm = TRUE)), by = cancer_type_plot]
  sig <- merge(sig, ymax, by = "cancer_type_plot", all.x = TRUE, sort = FALSE)
  global_max <- max(d[[rate_col]], na.rm = TRUE)
  sig[, bracket_y := pmax(group_max * 1.12, group_max + max(1, global_max * 0.012))]
  sig[, text_y := bracket_y + max(1, global_max * 0.018)]

  dodge <- position_dodge(width = 0.76)
  p <- ggplot(d, aes(cancer_type_plot, .data[[rate_col]],
                     fill = display_group, colour = display_group,
                     group = interaction(cancer_type_plot, display_group))) +
    geom_violin(trim = TRUE, width = 0.72, alpha = 0.25, linewidth = 0.45,
                position = dodge) +
    geom_boxplot(width = 0.15, fill = "white", outlier.shape = NA, linewidth = 0.45,
                 position = dodge) +
    geom_point(size = 0.85, alpha = 0.55,
               position = position_jitterdodge(jitter.width = 0.08, dodge.width = 0.76)) +
    geom_segment(data = sig, inherit.aes = FALSE,
                 aes(x = x_numeric - 0.19, xend = x_numeric + 0.19,
                     y = bracket_y, yend = bracket_y), linewidth = 0.40, colour = "black") +
    geom_segment(data = sig, inherit.aes = FALSE,
                 aes(x = x_numeric - 0.19, xend = x_numeric - 0.19,
                     y = bracket_y, yend = bracket_y * 0.97), linewidth = 0.40, colour = "black") +
    geom_segment(data = sig, inherit.aes = FALSE,
                 aes(x = x_numeric + 0.19, xend = x_numeric + 0.19,
                     y = bracket_y, yend = bracket_y * 0.97), linewidth = 0.40, colour = "black") +
    geom_text(data = sig, inherit.aes = FALSE,
              aes(x = x_numeric, y = text_y, label = significance),
              size = 3.0, colour = "black", vjust = 0) +
    scale_fill_manual(values = c("Normal" = "#3C5488", "Cancer" = "#E64B35")) +
    scale_colour_manual(values = c("Normal" = "#3C5488", "Cancer" = "#E64B35")) +
    scale_y_continuous(trans = pseudo_log_trans(base = 10, sigma = 1),
                       labels = label_number(scale_cut = cut_short_scale()),
                       expand = expansion(mult = c(0.02, 0.16))) +
    labs(x = "Cancer type", y = y_label, fill = NULL, colour = NULL,
         subtitle = "Tissue-matched Normal versus Cancer; significance is based on depth-adjusted BH-FDR") +
    theme_nature(base_size = 9) +
    theme(legend.position = "top", legend.direction = "horizontal",
          axis.text.x = element_text(angle = 45, hjust = 1, vjust = 1, size = 7.5))
  save_plot(p, output_name, width = 12.5, height = 5.8)
}

plot_cancer_types("gene_pairs_per_million_mapped", "Gene pair", "Gene pairs per million mapped reads",
                  "02D_gene_pair_burden_by_cancer_type")
plot_cancer_types("breakpoints_per_million_mapped", "Breakpoint", "Breakpoints per million mapped reads",
                  "02E_breakpoint_burden_by_cancer_type")
plot_cancer_types("isoforms_per_million_mapped", "Isoform", "Isoforms per million mapped reads",
                  "02F_isoform_burden_by_cancer_type")

audit <- data.table(
  metric = c("step01_available_samples", "samples_with_usable_bam_report", "samples_missing_bam_report",
             "cancer_samples_plotted", "normal_samples_plotted", "depth_adjustment",
             "gene_pair_definition", "breakpoint_definition", "isoform_definition"),
  value = c(nrow(samples), sum(burden$report_found & burden$cohort_consistent), nrow(missing_qc),
            sum(burden$report_found & burden$cohort_consistent & burden$cohort == "Cancer"),
            sum(burden$report_found & burden$cohort_consistent & burden$cohort == "Normal"),
            "Per-million mapped-read display + count regression offset(log(mapped_reads))",
            "Directional left-gene/right-gene pair, independent of breakpoints",
            "Step-01 primary 5-bp-standardised fusion breakpoint",
            "Breakpoint plus splice structure with 5-bp-fuzzy internal junction chain")
)
fwrite(audit, file.path(out, "02_analysis_audit.tsv"), sep = "\t")
message("Completed: ", out)
